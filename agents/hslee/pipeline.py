"""고정 단계 (LLM이 부르지 않음): 하네스(harness/agent.ts)가 LLM 실행 앞뒤에 정해진 순서로 부른다

    python pipeline.py prepare --input data/inputs/resume_0.pdf --work 작업폴더 [--dpi 300]
    python pipeline.py convert --work 작업폴더 --pred results/{exp}/pred/resume_0.hwpx
    python pipeline.py check --work 작업폴더          # 변환해 보기만 (MCP 도구 check_ir와 같은 함수)

결과는 stdout에 JSON 한 줄 (하네스가 읽어 trajectory에 [pipeline] 기록으로 남김). 오류가 나도 JSON으로 알림.

    prepare  작업 폴더에 input.pdf, page_k.png, schema.json, example.json만 두고 사용자 메시지를 만든다
             --draft면 draft.py로 ir.json 초안·수식 그림(eq_sheet_k.png)·draft_notes.md도 만든다
    convert  ir.json의 그림 crop: 표기를 PDF에서 잘라 ir_resolved.json → mapping/ir2hwpx.py → HWPX
"""
import argparse
import json
import re
import shutil
import sys
import traceback
from collections import Counter
from pathlib import Path

import pymupdf as fitz

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "mapping"))
from ir2hwpx import convert as ir2hwpx_convert  # noqa: E402

SCHEMA = ROOT / "mapping" / "schema" / "ir_v0.3.schema.json"
EXAMPLE = ROOT / "mapping" / "schema" / "example_v0.3.json"

# 그림: LLM은 잘라낼 수 없으므로 src에 "crop:p{쪽}:{x},{y},{w},{h}"(mm, 쪽 왼쪽 위 기준)를 쓰면 여기서 입력 PDF에서 잘라 준다
CROP_RE = re.compile(r"^crop:p(\d+):([\d.]+),([\d.]+),([\d.]+),([\d.]+)$")
MM = 72 / 25.4
CROP_DPI = 300


def user_prompt(n_pages: int, page_info: str, check_tool: bool = False, compare_tool: bool = False,
                render_tool: bool = False, draft: dict | None = None, img_ext: str = "png") -> str:
    pages = ", ".join(f"page_{i}.{img_ext}" for i in range(1, n_pages + 1))
    jsons = ", ".join(f"page_{i}.json" for i in range(1, n_pages + 1))
    if draft is not None:
        sheets = ", ".join(s["file"] for s in draft.get("eq_sheets", []))
        return (f"이 폴더의 ir.json은 입력 PDF에서 규칙으로 만든 초안이다 (쪽 크기: {page_info}). 먼저 draft_notes.md를 읽고, "
                f"쪽 이미지({pages})와 ir.json을 비교해 틀린 곳만 edit로 고쳐라. ir.json 전체를 다시 쓰지 마라. "
                + (f"수식 자리 {draft['equations']}개(TODO_EQ_n)는 수식 그림({sheets})의 EQ n을 보고 한글 수식 스크립트로 바꿔라. "
                   if draft.get("equations") else "")
                + ("고칠 때마다 check_ir로 검사해 통과시켜라. " if check_tool else "")
                + ("check_ir가 통과하면 render_pdf로 한글 렌더링을 입력 PDF와 비교하고, 어긋난 곳을 고쳐라. " if render_tool else "")
                + ("check_ir가 통과하면 compare_pdf로 입력 PDF와 비교해 알려 준 차이를 고쳐라. " if compare_tool else "")
                + "고칠 것이 없으면 그대로 끝내도 된다.")
    return (f"이 폴더의 쪽 이미지({pages})와 PDF에서 읽은 쪽 정보({jsons})를 read 도구로 모두 보고, "
            f"schema.json(JSON 스키마)과 example.json을 참고해 원본과 같은 모양의 문서를 ir.json으로 작성하라. "
            f"쪽 크기: {page_info}. "
            + ("ir.json을 쓴 뒤 check_ir 도구로 검사하고, 오류가 없을 때까지 고쳐 다시 검사하라. 통과해야 끝낸다."
               if check_tool else "끝나면 ir.json이 schema.json에 맞는지 다시 읽어 확인하라.")
            + (" check_ir가 통과하면 compare_pdf로 입력 PDF와 비교해 알려 준 차이를 고치고, 고친 뒤 check_ir를 다시 통과시켜라."
               if compare_tool else "")
            + (" check_ir가 통과하면 render_pdf로 한글 렌더링을 입력 PDF와 비교하고, 렌더링 차이 그림(render_diff_k.png)을 read로 본 뒤"
               " 어긋난 위치·크기·쪽 넘침을 고쳐라. 고친 뒤 check_ir를 다시 통과시켜라."
               if render_tool else ""))


# ------------------------------------------------------------------ PDF에서 그대로 읽은 쪽 정보 (page_k.json)
# 계산·추정 없이 PDF에 들어 있는 값만: 글자(span)·글꼴·크기·색·굵게/기울임 표시·좌표, 선·면, 그림, 쪽 크기.
# 좌표·길이는 mm(쪽 왼쪽 위 기준), 글자 크기는 pt. 문단·정렬·간격·표 구조 같은 계산값은 넣지 않는다.

PT2MM = 25.4 / 72
FLAG_NAMES = ((fitz.TEXT_FONT_SUPERSCRIPT, "superscript"), (fitz.TEXT_FONT_ITALIC, "italic"),
              (fitz.TEXT_FONT_SERIFED, "serif"), (fitz.TEXT_FONT_MONOSPACED, "mono"), (fitz.TEXT_FONT_BOLD, "bold"))


def _mm(v: float) -> float:
    return round(v * PT2MM, 2)


def _box(r) -> list:
    return [_mm(r[0]), _mm(r[1]), _mm(r[2]), _mm(r[3])]


def _hex(c) -> str | None:
    if c is None:
        return None
    if isinstance(c, int):                      # 글자 색 (sRGB 정수)
        return f"#{c:06X}"
    return "#" + "".join(f"{round(v * 255):02X}" for v in c[:3])   # 선·면 색 (0~1 실수)


def _font_name(name: str) -> str:
    """한글이 CP949 이름을 Latin-1로 넣은 글꼴 이름을 되돌림 (예: ÈÞ¸Õ¸íÁ¶ → 휴먼명조). 글자 값만 바꾸는 복원"""
    try:
        fixed = name.encode("latin1").decode("cp949")
        return fixed if fixed != name and any("가" <= ch <= "힣" for ch in fixed) else name
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name


def page_info_json(page, number: int) -> dict:
    fonts = {}
    for xref, ext, ftype, basefont, name, enc, *_ in page.get_fonts():
        base = basefont.split("+", 1)[-1]
        fonts[name] = {"name": _font_name(base), "type": ftype, "embedded": ext != "n/a"}
    by_base = {v["name"]: v for v in fonts.values()}

    lines = []
    for bi, b in enumerate(page.get_text("dict", sort=False)["blocks"]):
        if b["type"] != 0:
            continue
        for l in b["lines"]:
            spans = []
            for s in l["spans"]:
                if not s["text"]:
                    continue
                font = _font_name(s["font"])
                spans.append({
                    "text": s["text"], "font": font,
                    "font_type": (fonts.get(s["font"]) or by_base.get(font) or {}).get("type"),
                    "size": round(s["size"], 2), "color": _hex(s["color"]),
                    "flags": [n for bit, n in FLAG_NAMES if s["flags"] & bit],
                    "bbox": _box(s["bbox"]), "origin": [_mm(s["origin"][0]), _mm(s["origin"][1])],
                })
            if spans:
                lines.append({"block": bi, "bbox": _box(l["bbox"]), "dir": [round(v, 3) for v in l["dir"]],
                              "spans": spans})

    drawings = []
    for d in page.get_drawings():
        segs = []
        for it in d["items"]:
            if it[0] == "l":
                segs.append(["line", _mm(it[1].x), _mm(it[1].y), _mm(it[2].x), _mm(it[2].y)])
            elif it[0] == "re":
                segs.append(["rect", *_box(it[1])])
            elif it[0] == "qu":
                q = it[1]
                segs.append(["quad", *(_mm(v) for p in (q.ul, q.ur, q.lr, q.ll) for v in (p.x, p.y))])
            elif it[0] == "c":                    # 곡선: 시작점·조절점 2개·끝점
                segs.append(["curve", *(_mm(v) for p in it[1:5] for v in (p.x, p.y))])
        drawings.append({
            "bbox": _box(d["rect"]), "stroke": _hex(d.get("color")), "fill": _hex(d.get("fill")),
            "width": _mm(d["width"]) if d.get("width") else None,
            "dashes": d.get("dashes") if d.get("dashes") not in (None, "[] 0") else None,
            "closed": bool(d.get("closePath")), "segments": segs,
            "cap": {0: "flat", 1: "round", 2: "square"}.get((d.get("lineCap") or (0,))[0]) if d.get("color") else None,
        })

    images = [{"bbox": _box(i["bbox"]), "pixels": [i["width"], i["height"]], "xref": i.get("xref")}
              for i in page.get_image_info(xrefs=True)]

    r = page.rect
    return {
        "page": number, "size_mm": [_mm(r.width), _mm(r.height)], "rotation": page.rotation,
        "units": "좌표·길이 mm (쪽 왼쪽 위 기준, x 오른쪽·y 아래), 글자 크기 pt, 순서는 PDF에 들어 있는 순서",
        "fonts": list({v["name"]: v for v in fonts.values()}.values()),
        "lines": lines, "drawings": drawings, "images": images,
    }


def page_json_text(info: dict) -> str:
    """page_k.json 글: 줄·선·그림 하나가 한 줄 (read 도구가 한 줄 50KB를 넘으면 못 읽으므로 한 줄짜리 JSON을 쓰지 않음)"""
    head = {k: v for k, v in info.items() if k not in ("lines", "drawings", "images")}
    out = ["{"] + [f"{json.dumps(k)}: {json.dumps(v, ensure_ascii=False, separators=(',', ':'))}," for k, v in head.items()]
    for key in ("lines", "drawings", "images"):
        rows = [json.dumps(x, ensure_ascii=False, separators=(",", ":")) for x in info[key]]
        out.append(f'"{key}": [' + ("" if not rows else "\n  " + ",\n  ".join(rows) + "\n") + "]"
                   + ("," if key != "images" else ""))
    return "\n".join(out) + "\n}\n"


def prepare(input_pdf: Path, work: Path, dpi: int, check_tool: bool = False, compare_tool: bool = False,
            render_tool: bool = False, draft: bool = False, page_px: int | None = None) -> dict:
    """작업 폴더에 입력 PDF·쪽 PNG·스키마만 둔다"""
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    shutil.copy(input_pdf, work / "input.pdf")
    shutil.copy(SCHEMA, work / "schema.json")
    shutil.copy(EXAMPLE, work / "example.json")
    counts = []
    with fitz.open(work / "input.pdf") as pdf:
        for i, page in enumerate(pdf, 1):
            if page_px:                          # 작은 흑백 JPEG (긴 변 page_px): 프록시 요청 크기 제한(1MB) 때문
                z = page_px / max(page.rect.width, page.rect.height)
                page.get_pixmap(matrix=fitz.Matrix(z, z), colorspace=fitz.csGRAY).save(work / f"page_{i}.jpg", jpg_quality=70)
            else:
                page.get_pixmap(dpi=dpi).save(work / f"page_{i}.png")
            info = page_info_json(page, i)
            (work / f"page_{i}.json").write_text(page_json_text(info), encoding="utf-8")
            counts.append({"page": i, "lines": len(info["lines"]),
                           "spans": sum(len(l["spans"]) for l in info["lines"]),
                           "drawings": len(info["drawings"]), "images": len(info["images"]),
                           "kb": round((work / f"page_{i}.json").stat().st_size / 1024, 1)})
        n = len(pdf)
        r = pdf[0].rect
    w, h = round(r.width / MM, 1), round(r.height / MM, 1)
    page_info = f"{w} × {h} mm, {n}쪽"
    dinfo = None
    if draft:                                   # 규칙으로 만든 ir.json 초안 (LLM은 고치기만)
        import draft as draft_mod
        dinfo = draft_mod.write_draft(work / "input.pdf", work)
        shutil.copy(work / "ir.json", work / ".ir_draft.json")      # LLM이 망가뜨려 변환에 실패하면 이것으로 (convert)
        dinfo = {k: v for k, v in dinfo.items() if k != "char_styles"}
    return {"ok": True, "input": input_pdf.name, "pages": n, "page_mm": [w, h], "dpi": dpi, "page_json": counts,
            "draft": dinfo, "files": sorted(p.name for p in work.iterdir()),
            "user_prompt": user_prompt(n, page_info, check_tool, compare_tool, render_tool, dinfo, "jpg" if page_px else "png")}


def resolve_crops(ir_path: Path, pdf_path: Path, dpi: int = CROP_DPI) -> int:
    """image.src의 crop: 표기를 실제 PNG로 바꿔 ir_resolved.json에 저장. 잘라낸 개수 반환"""
    doc = json.loads(ir_path.read_text(encoding="utf-8"))
    out_dir = ir_path.parent / "crops"
    n = 0
    with fitz.open(pdf_path) as pdf:
        def walk(o):
            nonlocal n
            if isinstance(o, dict):
                im = o.get("image")
                if isinstance(im, dict) and isinstance(im.get("src"), str):
                    m = CROP_RE.match(im["src"].strip())
                    if m and 1 <= int(m[1]) <= len(pdf):
                        x, y, w, h = (float(v) * MM for v in m.groups()[1:])
                        out_dir.mkdir(exist_ok=True)
                        n += 1
                        name = f"crops/img_{n}.png"
                        pdf[int(m[1]) - 1].get_pixmap(dpi=dpi, clip=fitz.Rect(x, y, x + w, y + h)).save(ir_path.parent / name)
                        im["src"] = name
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(doc)
    (ir_path.parent / "ir_resolved.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return n


def convert(work: Path, pred: Path) -> dict:
    """ir.json → (그림 잘라 넣기) → HWPX. 실패하면 work/convert_errors.txt"""
    ir = work / "ir.json"
    if not ir.is_file():
        return {"ok": False, "error": "ir.json 없음", "errors": []}
    try:
        crops = resolve_crops(ir, work / "input.pdf")
        errs = ir2hwpx_convert(work / "ir_resolved.json", pred, work)
    except Exception as e:  # JSON 문법 오류 등
        crops, errs = 0, [f"{type(e).__name__}: {e}"]
    if errs:
        (work / "convert_errors.txt").write_text("\n".join(errs), encoding="utf-8")
        draft = work / ".ir_draft.json"
        if draft.is_file():                      # 규칙 초안으로 대신 변환 (LLM 수정이 문법·스키마를 깨뜨린 경우)
            try:
                crops = resolve_crops(draft, work / "input.pdf")
                d_errs = ir2hwpx_convert(work / "ir_resolved.json", pred, work)
            except Exception as e:
                d_errs = [f"{type(e).__name__}: {e}"]
            if not d_errs:
                return {"ok": True, "fallback": "draft", "crops": crops, "pred": str(pred), "bytes": pred.stat().st_size,
                        "llm_error": f"변환 오류 {len(errs)}개 → 초안으로 변환", "errors": errs[:5]}
        return {"ok": False, "crops": crops, "error": f"변환 오류 {len(errs)}개", "errors": errs}
    return {"ok": True, "crops": crops, "pred": str(pred), "bytes": pred.stat().st_size}


def json_lines(text: str) -> dict:
    """JSON 글에서 경로("sections/0/paragraphs/1")마다 시작 줄 번호(1부터). check_ir가 오류 위치를 알려 줄 때 씀"""
    import bisect
    from json.decoder import scanstring
    nl = [i for i, ch in enumerate(text) if ch == "\n"]
    line = lambda pos: bisect.bisect_right(nl, pos - 1) + 1
    out, ws = {}, re.compile(r"[ \t\r\n]*")
    num = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][-+]?\d+)?|true|false|null")

    def skip(i):
        return ws.match(text, i).end()

    def value(i, path):
        i = skip(i)
        out[path] = line(i)
        ch = text[i]
        if ch == "{":
            i = skip(i + 1)
            if text[i] == "}":
                return i + 1
            while True:
                key, i = scanstring(text, skip(i) + 1)
                i = skip(i) + 1                                   # ':'
                i = skip(value(i, f"{path}/{key}" if path else key))
                if text[i] == "}":
                    return i + 1
                i += 1                                            # ','
        if ch == "[":
            i, k = skip(i + 1), 0
            if text[i] == "]":
                return i + 1
            while True:
                i = skip(value(i, f"{path}/{k}" if path else str(k)))
                k += 1
                if text[i] == "]":
                    return i + 1
                i += 1
        if ch == '"':
            return scanstring(text, i + 1)[1]
        return num.match(text, i).end()

    value(0, "")
    return out


def _with_lines(errs: list, text: str) -> list:
    """'경로: 이유' 오류 앞에 ir.json 줄 번호를 붙임 (가장 깊게 맞는 경로 기준)"""
    try:
        lines = json_lines(text)
    except Exception:
        return errs
    out = []
    for e in errs:
        path = e.split(":", 1)[0].strip()
        p = path
        while p and p not in lines:
            p = p.rsplit("/", 1)[0] if "/" in p else ""
        out.append(f"{lines[p]}번째 줄 · {e}" if p in lines else e)
    return out


def todo_equations(work: Path) -> list:
    """ir.json에 남은 수식 자리(TODO_EQ_n): [(n, 줄 번호)]"""
    ir = work / "ir.json"
    if not ir.is_file():
        return []
    return [(m[1], k + 1) for k, row in enumerate(ir.read_text(encoding="utf-8").split("\n"))
            for m in re.finditer(r"TODO_EQ_(\d+)", row)]


def check(work: Path) -> dict:
    """ir.json을 최종 변환과 같은 코드(그림 잘라내기 → ir2hwpx)로 임시 폴더에서 변환해 보고 오류를 돌려준다.
    작업 폴더는 바꾸지 않는다. MCP 도구 check_ir가 씀"""
    import tempfile
    ir = work / "ir.json"
    if not ir.is_file():
        return {"ok": False, "errors": ["ir.json 없음: 먼저 ir.json을 write 도구로 쓰세요"]}
    text = ir.read_text(encoding="utf-8")
    try:
        json.loads(text)
    except json.JSONDecodeError as e:
        rows = text.split("\n")
        near = "\n".join(f"  {k + 1:>5}| {rows[k][:200]}" for k in range(max(0, e.lineno - 3), min(len(rows), e.lineno + 2)))
        return {"ok": False, "errors": [f"JSON 문법 오류: {e.lineno}번째 줄 {e.colno}번째 글자 근처 ({e.msg})\n{near}"]}
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        shutil.copy(ir, t / "ir.json")
        if (work / "crops").is_dir():                    # 최종 변환(image_dir = 작업 폴더)과 같은 그림을 찾게
            shutil.copytree(work / "crops", t / "crops")
        try:
            crops = resolve_crops(t / "ir.json", work / "input.pdf")
            errs = ir2hwpx_convert(t / "ir_resolved.json", t / "check.hwpx", t)
        except Exception as e:
            crops, errs = 0, [f"{type(e).__name__}: {e}"]
        errs = [e.replace(str(t) + "/", "").replace(str(t), "") for e in errs]   # 임시 경로는 숨김
    return {"ok": not errs, "crops": crops, "errors": _with_lines(errs, text)}


# ------------------------------------------------------------------ compare_pdf: ir.json ↔ 입력 PDF (렌더링 없이)
# 정답을 쓰지 않고 작업 폴더의 page_k.json(입력 PDF에서 그대로 읽은 값)과 ir.json을 비교한다. MCP 도구 compare_pdf가 씀.
# 렌더링을 하지 않으므로 줄 나눔·쪽 넘침은 모르고, 글자·크기·색·개수·고정 좌표처럼 JSON에 직접 적힌 값만 본다.

# PDF에 찍히는 영문 글꼴 이름 → 한글이 아는 글꼴 이름 (한글이 설치되지 않은 글꼴을 대체해 그린 이름일 수 있음)
PDF_FONT_KO = {
    "hcrbatang": "함초롬바탕", "hcrdotum": "함초롬돋움", "h2hdrm": "HY헤드라인M", "h2gtrm": "HY견고딕",
    "h2mjrm": "HY견명조", "haansoftbatang": "한컴바탕", "haansoftdotum": "한컴돋움",
    "hansantteutdotumregular": "한컴 산뜻돋움", "hansantteutdotumbold": "한컴 산뜻돋움",
    "malgungothic": "맑은 고딕", "malgungothicbold": "맑은 고딕", "batang": "바탕", "dotum": "돋움",
    "gulim": "굴림", "gungsuh": "궁서", "hywulm": "HY울릉도M", "timesnewromanpsmt": "Times New Roman",
    "timesnewromanps-boldmt": "Times New Roman", "bookantiqua": "Book Antiqua", "calibri": "Calibri",
    "calibri-bold": "Calibri", "arialmt": "Arial",
}
PUA = re.compile(r"[-]")


def _font_key(name: str) -> str:
    return re.sub(r"[\s_]", "", (name or "")).lower()


def _ir_chars(doc: dict):
    """ir.json의 글자(공백 제외)를 문서 순서로: (글자, charStyle, JSON 경로)"""
    out = []

    def paras(ps, path):
        for i, p in enumerate(ps):
            for j, it in enumerate(p.get("items", [])):
                ip = f"{path}/{i}/items/{j}"
                if "text" in it:
                    out.extend((c, it.get("charStyle"), ip) for c in it["text"] if not c.isspace())
                for key in ("table", "image", "textbox", "shape"):
                    o = it.get(key)
                    if not isinstance(o, dict):
                        continue
                    if key == "table":
                        for r, row in enumerate(o.get("rows", [])):
                            for c, cell in enumerate(row.get("cells", [])):
                                paras(cell.get("paragraphs", []), f"{ip}/table/rows/{r}/cells/{c}/paragraphs")
                    if key == "textbox":
                        paras(o.get("paragraphs", []), f"{ip}/textbox/paragraphs")
                    if o.get("caption"):
                        paras(o["caption"].get("paragraphs", []), f"{ip}/{key}/caption/paragraphs")
                if "note" in it:
                    paras(it.get("paragraphs", []), f"{ip}/paragraphs")
    for k in ("headers", "footers"):
        for i, h in enumerate(doc.get(k, [])):
            paras(h.get("paragraphs", []), f"{k}/{i}/paragraphs")
    for s, sec in enumerate(doc.get("sections", [])):
        paras(sec.get("paragraphs", []), f"sections/{s}/paragraphs")
    return out


def _segments(idx: list, gap=1):
    """연속된 번호 묶음"""
    segs, cur = [], []
    for i in idx:
        if cur and i - cur[-1] > gap:
            segs.append(cur)
            cur = []
        cur.append(i)
    return segs + ([cur] if cur else [])


def compare_pdf(work: Path) -> dict:
    import difflib
    ir_path = work / "ir.json"
    if not ir_path.is_file():
        return {"ok": False, "error": "ir.json 없음: 먼저 ir.json을 쓰세요"}
    text = ir_path.read_text(encoding="utf-8")
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as e:
        return {"ok": False, "error": f"ir.json JSON 문법 오류 {e.lineno}번째 줄 (check_ir로 먼저 고치세요)"}
    try:
        lines_of = json_lines(text)
    except Exception:
        lines_of = {}

    def line_of(path):
        p = path
        while p and p not in lines_of:
            p = p.rsplit("/", 1)[0] if "/" in p else ""
        return lines_of.get(p)

    pages = [json.loads(f.read_text(encoding="utf-8"))
             for f in sorted(work.glob("page_*.json"), key=lambda f: int(re.findall(r"\d+", f.stem)[0]))]
    chars = {c.get("id"): c for c in (doc.get("styles", {}).get("char") or []) if isinstance(c, dict)}
    report = {"ok": True}

    # 1. 글자: PDF 글자(공백·수식 글자 제외)와 JSON 글자를 순서대로 맞댐
    pdf = []                                         # (글자, 쪽, span)
    eq_spans = 0
    for pg in pages:
        for ln in pg.get("lines", []):
            spans = ln.get("spans", [])
            # 수식: HyhwpEQ 글자 조각과 그에 바로 붙은 조각(lim·sin·→ 등 일반 글꼴로 그려지는 수식 글자)은 글자 비교에서 뺌
            eq = [sp.get("font") == "HyhwpEQ" for sp in spans]
            for _ in range(len(spans)):
                grown = False
                for i in range(len(spans)):
                    if eq[i]:
                        continue
                    for j in (i - 1, i + 1):
                        if 0 <= j < len(spans) and eq[j]:
                            gap = max(spans[i]["bbox"][0] - spans[j]["bbox"][2], spans[j]["bbox"][0] - spans[i]["bbox"][2])
                            if gap < 1.0 and len(spans[i]["text"].strip()) <= 6:
                                eq[i] = grown = True
                                break
                if not grown:
                    break
            for sp, is_eq in zip(spans, eq):
                if is_eq:
                    eq_spans += 1
                    continue
                for c in sp.get("text", ""):
                    if not c.isspace() and not PUA.match(c):
                        pdf.append((c, pg["page"], sp))
    irc = _ir_chars(doc)
    a, b = "".join(c for c, *_ in pdf), "".join(c for c, *_ in irc)
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    matched_a, matched_b, pairs = set(), set(), []
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            matched_a.add(blk.a + k)
            matched_b.add(blk.b + k)
            pairs.append((blk.a + k, blk.b + k))
    miss = [s for s in _segments([i for i in range(len(a)) if i not in matched_a])]
    extra = [s for s in _segments([i for i in range(len(b)) if i not in matched_b])]
    rest_b = "".join(b[i] for i in range(len(b)) if i not in matched_b)
    rest_a = "".join(a[i] for i in range(len(a)) if i not in matched_a)
    def elsewhere(seg, rest):
        """순서만 다른가: 덩어리의 3글자 조각 대부분이 상대편의 남은 글자에 있음 (각주·머리말·표 순서 등)"""
        if len(seg) < 3:
            return seg in rest
        grams = [seg[i:i + 3] for i in range(len(seg) - 2)]
        return sum(g in rest for g in grams) >= 0.6 * len(grams)

    number = re.compile(r"^[\d\-–()\[\].,·]{1,6}$")       # 쪽 번호·자동 번호처럼 PDF에만 있는 짧은 번호
    missing, moved, extras, numbers = [], 0, [], 0
    for s in miss:
        seg = "".join(a[i] for i in s)
        if number.match(seg):
            numbers += len(seg)
            continue
        if elsewhere(seg, rest_b):
            moved += len(seg)
            continue
        sp = pdf[s[0]][2]
        missing.append({"text": seg[:60], "chars": len(seg), "page": pdf[s[0]][1], "y_mm": sp["bbox"][1], "x_mm": sp["bbox"][0]})
    for s in extra:
        seg = "".join(b[i] for i in s)
        if number.match(seg) or elsewhere(seg, rest_a):
            continue
        path = irc[s[0]][2]
        extras.append({"text": seg[:60], "chars": len(seg), "path": path, "line": line_of(path)})
    missing.sort(key=lambda m: -m["chars"])
    extras.sort(key=lambda m: -m["chars"])
    report["text"] = {"pdf_chars": len(a), "json_chars": len(b), "matched": len(pairs),
                      "coverage": round((len(pairs) + moved + numbers) / max(1, len(a)), 4), "order_only": moved,
                      "numbers_only": numbers, "equation_spans_skipped": eq_spans,
                      "missing": missing[:15], "missing_chars": sum(m["chars"] for m in missing),
                      "extra": extras[:15], "extra_chars": sum(m["chars"] for m in extras)}

    # 2. 글자 크기·색: 맞대어진 글자마다 JSON charStyle 값과 PDF span 값 비교 (charStyle별로 모음)
    by_style = {}
    for ia, ib in pairs:
        sp, (_, sid, path) = pdf[ia][2], irc[ib]
        st = by_style.setdefault(sid, {"n": 0, "size": Counter(), "color": Counter(), "path": path})
        st["n"] += 1
        st["size"][round(sp["size"], 1)] += 1
        st["color"][(sp.get("color") or "#000000").upper()] += 1
    style_issues = []
    for sid, st in by_style.items():
        cs = chars.get(sid) or {}
        size, n = cs.get("size"), st["n"]
        top_size, k = st["size"].most_common(1)[0]
        if n < 3:                                    # 글자 몇 개짜리는 판단하지 않음 (소음)
            continue
        if size is not None and abs(top_size - size) > 0.15 and k >= 0.6 * n:
            style_issues.append({"charStyle": sid, "what": "size", "json": size, "pdf": top_size, "chars": k, "of": n,
                                 "line": line_of(f"styles/char/{list(chars).index(sid)}") if sid in chars else None})
        top_col, k = st["color"].most_common(1)[0]
        if top_col != (cs.get("color") or "#000000").upper() and k >= 0.6 * n:
            style_issues.append({"charStyle": sid, "what": "color", "json": cs.get("color", "#000000"), "pdf": top_col,
                                 "chars": k, "of": n})
    style_issues.sort(key=lambda s: -s["chars"])
    report["styles"] = style_issues[:15]

    # 3. 글꼴 이름: PDF 영문 이름을 그대로 쓰면 한글이 모르는 글꼴로 보고 다른 글꼴로 바꿔 그릴 수 있음
    font_issues = []
    for c in chars.values():
        for lang, name in [("font", c.get("font"))] + [(f"fonts.{k}", v) for k, v in (c.get("fonts") or {}).items()]:
            ko = PDF_FONT_KO.get(_font_key(name))
            if ko and ko != name:
                font_issues.append({"charStyle": c.get("id"), "field": lang, "json": name, "suggest": ko})
    report["fonts"] = font_issues[:15]

    # 4. 수식: 개수와 크기 누락
    eqs = []

    def walk(o):
        if isinstance(o, dict):
            if "equation" in o and isinstance(o.get("equation"), str):
                eqs.append(o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(doc)
    pdf_eq = 0                                       # PDF 수식: HyhwpEQ 글자 조각이 붙어 있는 덩어리 수 (대략)
    for pg in pages:
        for ln in pg.get("lines", []):
            prev = None
            for sp in ln.get("spans", []):
                is_eq = sp.get("font") == "HyhwpEQ"
                if is_eq and not (prev and prev.get("font") == "HyhwpEQ" and sp["bbox"][0] - prev["bbox"][2] < 1.5):
                    pdf_eq += 1
                prev = sp
    report["equations"] = {"json": len(eqs), "pdf_approx": pdf_eq,
                           "no_size": sum(1 for e in eqs if not e.get("width") or not e.get("height"))}

    # 5. 여백: PDF 글자가 차지하는 가로 범위가 JSON 쪽 여백 안에 드는가
    pg_info = doc.get("page") or {}
    mg = pg_info.get("margin") or {}
    xs = [sp["bbox"] for pg in pages for ln in pg.get("lines", []) for sp in ln.get("spans", []) if sp.get("text", "").strip()]
    margin = {}
    if xs and mg and pg_info.get("width"):
        left, right = min(b[0] for b in xs), max(b[2] for b in xs)
        if left < mg.get("left", 0) - 1:
            margin["left"] = {"json_margin": mg.get("left"), "pdf_text_starts_x": round(left, 1)}
        if right > pg_info["width"] - mg.get("right", 0) + 1:
            margin["right"] = {"json_margin": mg.get("right"), "pdf_text_ends_x": round(right, 1),
                               "body_right_edge": round(pg_info["width"] - mg.get("right", 0), 1)}
        if pages and abs(pages[0]["size_mm"][0] - pg_info["width"]) > 1 or pages and abs(pages[0]["size_mm"][1] - pg_info.get("height", 0)) > 1:
            margin["page_size"] = {"json": [pg_info["width"], pg_info.get("height")], "pdf": pages[0]["size_mm"]}
    report["margin"] = margin

    # 6. 그림·선: 개수와 고정 위치
    imgs, lines_ = [], []

    def walk2(o, path=""):
        if isinstance(o, dict):
            if "image" in o and isinstance(o["image"], dict):
                imgs.append((o["image"], path))
            if "shape" in o and isinstance(o["shape"], dict) and o["shape"].get("kind") == "line":
                lines_.append((o["shape"], path))
            for k, v in o.items():
                walk2(v, f"{path}/{k}" if path else k)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk2(v, f"{path}/{i}")
    walk2(doc)
    pdf_imgs = [(pg["page"], im["bbox"]) for pg in pages for im in pg.get("images", [])]
    pdf_segs = [(pg["page"], s[1:5]) for pg in pages for d in pg.get("drawings", []) if d.get("stroke")
                for s in d.get("segments", []) if s[0] == "line"]
    obj = {"images": {"json": len(imgs), "pdf": len(pdf_imgs)}, "lines": {"json": len(lines_), "pdf_line_segments": len(pdf_segs)},
           "far_lines": []}
    for sh, path in lines_:
        if not sh.get("start") or not sh.get("end"):
            continue
        (x1, y1), (x2, y2) = sh["start"], sh["end"]
        best = min((max(abs(x1 - s[0]) + abs(y1 - s[1]), abs(x2 - s[2]) + abs(y2 - s[3])) for _, s in pdf_segs), default=None)
        best2 = min((max(abs(x1 - s[2]) + abs(y1 - s[3]), abs(x2 - s[0]) + abs(y2 - s[1])) for _, s in pdf_segs), default=None)
        d = min(v for v in (best, best2) if v is not None) if pdf_segs else None
        if d is not None and d > 3:
            obj["far_lines"].append({"path": path, "line": line_of(path), "start": sh["start"], "end": sh["end"], "nearest_pdf_mm": round(d, 1)})
    obj["far_lines"] = obj["far_lines"][:10]
    report["objects"] = obj
    return report


def format_compare(r: dict) -> str:
    """compare_pdf 결과를 모델이 읽기 좋은 글로"""
    if not r.get("ok"):
        return r.get("error", "비교 실패")
    t = r["text"]
    L = [f"[글자] 입력 PDF 글자 {t['pdf_chars']}개 중 {t['matched']}개가 ir.json과 맞음 ({t['coverage']:.1%}), "
         f"빠진 글자 {t['missing_chars']}개, 남는 글자 {t['extra_chars']}개, 순서만 다른 글자 {t['order_only']}개"]
    for m in t["missing"][:8]:
        L.append(f"  - 빠짐: {m['page']}쪽 y={m['y_mm']:.0f}mm 근처 \"{m['text']}\"")
    for m in t["extra"][:8]:
        L.append(f"  - 남음(PDF에 없음): ir.json {m['line']}번째 줄 ({m['path']}) \"{m['text']}\"")
    if r["styles"]:
        L.append("[글자 크기·색] charStyle 값이 입력 PDF와 다름")
        for s in r["styles"][:10]:
            L.append(f"  - {s['charStyle']}: {s['what']} JSON {s['json']} → PDF {s['pdf']} (맞대어진 글자 {s['chars']}/{s['of']}개)")
    if r["fonts"]:
        L.append("[글꼴 이름] PDF에 찍힌 영문 이름을 그대로 쓰면 한글이 모르는 글꼴로 보고 바꿔 그릴 수 있음 → 한글 이름 권장")
        for f in r["fonts"][:10]:
            L.append(f"  - {f['charStyle']} {f['field']}: \"{f['json']}\" → \"{f['suggest']}\"")
    e = r["equations"]
    if e["json"] or e["pdf_approx"]:
        L.append(f"[수식] ir.json {e['json']}개, 입력 PDF 수식 덩어리 약 {e['pdf_approx']}개, 크기(width·height) 없는 수식 {e['no_size']}개")
    if r["margin"]:
        L.append(f"[쪽·여백] {json.dumps(r['margin'], ensure_ascii=False)}")
    o = r["objects"]
    L.append(f"[개체] 그림 ir.json {o['images']['json']}개 / PDF {o['images']['pdf']}개, 선 ir.json {o['lines']['json']}개 / PDF 선분 {o['lines']['pdf_line_segments']}개")
    for f in o["far_lines"][:6]:
        L.append(f"  - 선 위치: ir.json {f['line']}번째 줄 start={f['start']} end={f['end']}, 가장 가까운 PDF 선과 {f['nearest_pdf_mm']}mm 차이")
    L.append("(렌더링 없이 ir.json 값과 입력 PDF 값을 직접 비교한 결과. 줄 나눔·쪽 넘침은 알 수 없음)")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="고정 단계 (하네스가 부름)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--input", required=True)
    p.add_argument("--work", required=True)
    p.add_argument("--dpi", type=int, default=300)
    p.add_argument("--check-tool", action="store_true", help="사용자 메시지에 check_ir 도구 사용을 넣음")
    p.add_argument("--compare-tool", action="store_true", help="사용자 메시지에 compare_pdf 도구 사용을 넣음")
    p.add_argument("--render-tool", action="store_true", help="사용자 메시지에 render_pdf 도구 사용을 넣음")
    p.add_argument("--draft", action="store_true", help="ir.json 초안을 규칙으로 만들어 둠 (draft.py)")
    p.add_argument("--page-px", type=int, help="쪽 이미지를 긴 변 이 픽셀의 흑백 JPEG로 (page_k.jpg)")
    c = sub.add_parser("convert")
    c.add_argument("--work", required=True)
    c.add_argument("--pred", required=True)
    k = sub.add_parser("check")
    k.add_argument("--work", required=True)
    cp = sub.add_parser("compare")
    cp.add_argument("--work", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "prepare":
            out = prepare(Path(a.input), Path(a.work), a.dpi, a.check_tool, a.compare_tool, a.render_tool, a.draft, a.page_px)
        elif a.cmd == "check":
            out = check(Path(a.work))
        elif a.cmd == "compare":
            out = compare_pdf(Path(a.work))
        else:
            out = convert(Path(a.work), Path(a.pred))
    except Exception as e:
        out = {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()}
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
