"""고정 단계 (LLM이 부르지 않음): 하네스(harness/agent.ts)가 LLM 실행 앞뒤에 정해진 순서로 부른다

    python pipeline.py prepare --input data/inputs/resume_0.pdf --work 작업폴더 [--dpi 300]
    python pipeline.py convert --work 작업폴더 --pred results/{exp}/pred/resume_0.hwpx
    python pipeline.py check --work 작업폴더          # 변환해 보기만 (MCP 도구 check_ir와 같은 함수)

결과는 stdout에 JSON 한 줄 (하네스가 읽어 trajectory에 [pipeline] 기록으로 남김). 오류가 나도 JSON으로 알림.

    prepare  작업 폴더에 input.pdf, page_k.png, schema.json, example.json만 두고 사용자 메시지를 만든다
    convert  ir.json의 그림 crop: 표기를 PDF에서 잘라 ir_resolved.json → mapping/ir2hwpx.py → HWPX
"""
import argparse
import json
import re
import shutil
import sys
import traceback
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


def user_prompt(n_pages: int, page_info: str, check_tool: bool = False) -> str:
    pages = ", ".join(f"page_{i}.png" for i in range(1, n_pages + 1))
    jsons = ", ".join(f"page_{i}.json" for i in range(1, n_pages + 1))
    return (f"이 폴더의 쪽 이미지({pages})와 PDF에서 읽은 쪽 정보({jsons})를 read 도구로 모두 보고, "
            f"schema.json(JSON 스키마)과 example.json을 참고해 원본과 같은 모양의 문서를 ir.json으로 작성하라. "
            f"쪽 크기: {page_info}. "
            + ("ir.json을 쓴 뒤 check_ir 도구로 검사하고, 오류가 없을 때까지 고쳐 다시 검사하라. 통과해야 끝낸다."
               if check_tool else "끝나면 ir.json이 schema.json에 맞는지 다시 읽어 확인하라."))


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


def prepare(input_pdf: Path, work: Path, dpi: int, check_tool: bool = False) -> dict:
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
            page.get_pixmap(dpi=dpi).save(work / f"page_{i}.png")
            info = page_info_json(page, i)
            (work / f"page_{i}.json").write_text(json.dumps(info, ensure_ascii=False, separators=(",", ":")),
                                                 encoding="utf-8")
            counts.append({"page": i, "lines": len(info["lines"]),
                           "spans": sum(len(l["spans"]) for l in info["lines"]),
                           "drawings": len(info["drawings"]), "images": len(info["images"]),
                           "kb": round((work / f"page_{i}.json").stat().st_size / 1024, 1)})
        n = len(pdf)
        r = pdf[0].rect
    w, h = round(r.width / MM, 1), round(r.height / MM, 1)
    page_info = f"{w} × {h} mm, {n}쪽"
    return {"ok": True, "input": input_pdf.name, "pages": n, "page_mm": [w, h], "dpi": dpi, "page_json": counts,
            "files": sorted(p.name for p in work.iterdir()), "user_prompt": user_prompt(n, page_info, check_tool)}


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


def main():
    ap = argparse.ArgumentParser(description="고정 단계 (하네스가 부름)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--input", required=True)
    p.add_argument("--work", required=True)
    p.add_argument("--dpi", type=int, default=300)
    p.add_argument("--check-tool", action="store_true", help="사용자 메시지에 check_ir 도구 사용을 넣음")
    c = sub.add_parser("convert")
    c.add_argument("--work", required=True)
    c.add_argument("--pred", required=True)
    k = sub.add_parser("check")
    k.add_argument("--work", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "prepare":
            out = prepare(Path(a.input), Path(a.work), a.dpi, a.check_tool)
        elif a.cmd == "check":
            out = check(Path(a.work))
        else:
            out = convert(Path(a.work), Path(a.pred))
    except Exception as e:
        out = {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()}
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
