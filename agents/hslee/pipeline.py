"""고정 단계 (LLM이 부르지 않음): 하네스(harness/agent.ts)가 LLM 실행 앞뒤에 정해진 순서로 부른다

    python pipeline.py prepare --input data/inputs/resume_0.pdf --work 작업폴더 [--dpi 300]
    python pipeline.py convert --work 작업폴더 --pred results/{exp}/pred/resume_0.hwpx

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

SCHEMA = ROOT / "mapping" / "schema" / "ir_v0.2.schema.json"
EXAMPLE = ROOT / "mapping" / "schema" / "example_v0.2.json"

# 그림: LLM은 잘라낼 수 없으므로 src에 "crop:p{쪽}:{x},{y},{w},{h}"(mm, 쪽 왼쪽 위 기준)를 쓰면 여기서 입력 PDF에서 잘라 준다
CROP_RE = re.compile(r"^crop:p(\d+):([\d.]+),([\d.]+),([\d.]+),([\d.]+)$")
MM = 72 / 25.4
CROP_DPI = 300


def user_prompt(n_pages: int, page_info: str) -> str:
    pages = ", ".join(f"page_{i}.png" for i in range(1, n_pages + 1))
    return (f"이 폴더의 쪽 이미지({pages})를 read 도구로 모두 보고, schema.json(JSON 스키마)과 example.json을 참고해 "
            f"원본과 같은 모양의 문서를 ir.json으로 작성하라. 쪽 크기: {page_info}. "
            f"끝나면 ir.json이 schema.json에 맞는지 다시 읽어 확인하라.")


def prepare(input_pdf: Path, work: Path, dpi: int) -> dict:
    """작업 폴더에 입력 PDF·쪽 PNG·스키마만 둔다"""
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    shutil.copy(input_pdf, work / "input.pdf")
    shutil.copy(SCHEMA, work / "schema.json")
    shutil.copy(EXAMPLE, work / "example.json")
    with fitz.open(work / "input.pdf") as pdf:
        for i, page in enumerate(pdf, 1):
            page.get_pixmap(dpi=dpi).save(work / f"page_{i}.png")
        n = len(pdf)
        r = pdf[0].rect
    w, h = round(r.width / MM, 1), round(r.height / MM, 1)
    page_info = f"{w} × {h} mm, {n}쪽"
    return {"ok": True, "input": input_pdf.name, "pages": n, "page_mm": [w, h], "dpi": dpi,
            "files": sorted(p.name for p in work.iterdir()), "user_prompt": user_prompt(n, page_info)}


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


def main():
    ap = argparse.ArgumentParser(description="고정 단계 (하네스가 부름)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--input", required=True)
    p.add_argument("--work", required=True)
    p.add_argument("--dpi", type=int, default=300)
    c = sub.add_parser("convert")
    c.add_argument("--work", required=True)
    c.add_argument("--pred", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "prepare":
            out = prepare(Path(a.input), Path(a.work), a.dpi)
        else:
            out = convert(Path(a.work), Path(a.pred))
    except Exception as e:
        out = {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()}
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
