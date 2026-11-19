"""HWPX → 요소별 구역 (색칠 → 한글 PDF 한 번 → PDF의 색 값으로 구역)

요소마다 서로 '정확히' 다른 색을 칠하고, 한글로 PDF를 한 번 저장한 뒤
PDF에 벡터로 남은 색(글자 조각의 색, 면·선의 색)을 정확히 비교해 요소별 상자를 만든다.
픽셀(PNG)로 판정하면 요소가 많을 때 색이 섞이지만(exam_1: 720색, 가장 가까운 두 색 차이 1~2),
PDF의 색 값은 그대로 남아서 요소 수와 상관없이 한 번에 된다.

사용법 (scripts 폴더에서, 한글 필요):
    python zonemap.py "..\\data\\시험지(exam)\\exam_1.hwpx" exam_1\\zones --pages 16 17
    python zonemap.py 예측.hwpx pred\\zones                  # 예측은 문서 전체 = 평가 쪽

결과 (출력 폴더):
    zones.json             요소별 구역 (쪽 번호 = 평가 쪽 순서 1, 2 ...)
    zones_debug_k.png      k번째 평가 쪽에 모든 구역 상자를 그린 확인용 그림
    page_k.png             색칠본 렌더링 (확인용)
    full.pdf               색칠본 PDF
    original.pdf           원본 PDF (그림이 있을 때만, M7 그림 비교용)
    colored.hwpx, colored.colors.json   색칠본과 색 대응표
    equations.json         수식 VisualString
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from colorize import SUPPORTED, colorize          # noqa: E402
from hwpx_parse import parse_hwpx                 # noqa: E402
from render import Hangul, render                 # noqa: E402
from zones import extract_pdf                     # noqa: E402


def draw_all(zones: dict, out_dir: Path):
    from PIL import Image, ImageDraw
    for png in sorted(out_dir.glob("page_*.png"), key=lambda p: int(p.stem.split("_")[1])):
        k = int(png.stem.split("_")[1])
        im = Image.open(png).convert("RGB")
        dr = ImageDraw.Draw(im)
        for eid, z in zones.items():
            c = (z["color"] or "#555555").lstrip("#")
            dark = tuple(int(int(c[i:i + 2], 16) * 0.55) for i in (0, 2, 4))   # 연한 색 → 진하게 해서 테두리로
            for p in z["parts"]:
                if p["page"] == k:
                    dr.rectangle(p["bbox_px"], outline=dark, width=4)
                    dr.text((p["bbox_px"][0] + 3, p["bbox_px"][1] - 24), eid, fill=dark)
        im.save(out_dir / f"zones_debug_{k}.png")


def add_tables(zones: dict, els: list):
    """표 구역 = 그 표의 칸 구역들을 쪽마다 감싸는 상자 (표 자체는 색칠하지 않음)"""
    for e in els:
        if e.kind != "table":
            continue
        by_page = {}
        for c in els:
            if c.parent == e.eid and c.eid in zones:
                for p in zones[c.eid]["parts"]:
                    b = by_page.get(p["page"])
                    x0, y0, x1, y1 = p["bbox_px"]
                    by_page[p["page"]] = [x0, y0, x1, y1] if b is None else \
                        [min(b[0], x0), min(b[1], y0), max(b[2], x1), max(b[3], y1)]
        zones[e.eid] = {"kind": "table", "parent": e.parent, "color": None,
                        "parts": [{"page": k, "bbox_px": b} for k, b in sorted(by_page.items())]}
    return zones


def zonemap(hwp, src: Path, out_dir: Path, pages=None, dpi=300):
    t0 = time.time()
    els = parse_hwpx(src)
    skipped = sorted({e.kind for e in els if e.kind not in SUPPORTED})
    out_dir.mkdir(parents=True, exist_ok=True)
    colored = out_dir / "colored.hwpx"
    cmap, _, colors_json = colorize(src, colored)
    render(hwp, colored, out_dir, dpi, pages)                      # full.pdf + 평가 쪽 PNG + equations.json
    zones, out = extract_pdf(colors_json, out_dir / "full.pdf", out_dir, pages, dpi)
    add_tables(zones, els)
    order = {e.eid: i for i, e in enumerate(els)}
    zones = dict(sorted(zones.items(), key=lambda kv: order.get(kv[0], 1 << 30)))
    data = json.loads(out.read_text(encoding="utf-8"))
    data["zones"] = zones
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    if any(e.kind == "picture" for e in els):       # 그림 내용 비교(M7 SSIM)용 원본 PDF
        hwp.to_pdf(src, out_dir / "original.pdf")
    draw_all(zones, out_dir)
    n = sum(bool(z["parts"]) for z in zones.values())
    print(f"{src.name}: 색칠 {len(cmap)}개, 평가 쪽에 보이는 요소 {n}개, {time.time() - t0:.0f}초"
          + (f"  (미지원 종류 제외: {', '.join(skipped)})" if skipped else ""))
    print(f"→ {out}")
    return zones


def main():
    ap = argparse.ArgumentParser(description="HWPX → 요소별 구역 (PDF 색 값 기준)")
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--pages", type=int, nargs="*", help="평가 쪽 (1부터). 없으면 문서 전체")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--module-name", default="FilePathCheckerModule")
    ap.add_argument("--show", action="store_true")
    args = ap.parse_args()
    src = Path(args.src).resolve()
    if src.suffix.lower() != ".hwpx" or not src.is_file():
        sys.exit(f"입력은 있는 .hwpx 파일이어야 합니다: {args.src}")
    hwp = Hangul(args.module_name, args.show)
    try:
        zonemap(hwp, src, Path(args.out).resolve(), args.pages or None, args.dpi)
    finally:
        hwp.quit()


if __name__ == "__main__":
    main()
