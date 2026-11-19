"""색칠 전후 배치가 같은지 확인 (원본 PDF vs 색칠본 PDF의 글자 위치 비교)

색칠은 색 속성만 바꾸므로 글자 위치는 그대로여야 한다. 원본을 한글로 PDF 저장하고,
zonemap.py가 만든 색칠본 PDF(full.pdf)와 쪽마다 글자를 순서대로 맞대어 위치 차이를 잰다.

사용법 (scripts 폴더에서, 한글 필요):
    python zonemap.py test_metrics.hwpx tm\\gt                  # 먼저 색칠본 PDF 만들기
    python check_layout.py test_metrics.hwpx tm\\gt
    python check_layout.py "..\\data\\시험지(exam)\\exam_1.hwpx" exam_1\\zones --pages 16 17

결과:
    쪽마다 글자 수(원본/색칠본), 글자가 같은지, 위치 차이 최대·평균 (mm)
    → 출력 폴더/original.pdf (원본 PDF), layout_check.json
판정: 글자 수와 글자가 같고 위치 차이 최대가 --tol(기본 0.1mm, 300 DPI에서 약 1픽셀) 이하이면 "같음"
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render import Hangul                         # noqa: E402

try:
    import pymupdf as fitz
except ImportError:
    import fitz

PT2MM = 25.4 / 72


def chars(page):
    """쪽의 글자를 그려진 순서대로 [(글자, x0, y0, x1, y1)]"""
    out = []
    for b in page.get_text("rawdict")["blocks"]:
        for line in b.get("lines", []):
            for sp in line["spans"]:
                for ch in sp["chars"]:
                    if ch["c"].strip():
                        out.append((ch["c"], *ch["bbox"]))
    return out


def compare(orig_pdf: Path, color_pdf: Path, pages=None, tol=0.1):
    a, b = fitz.open(orig_pdf), fitz.open(color_pdf)
    result = {"page_count": [a.page_count, b.page_count], "pages": [], "same": a.page_count == b.page_count}
    use = pages or list(range(1, min(a.page_count, b.page_count) + 1))
    for p in use:
        ca, cb = chars(a[p - 1]), chars(b[p - 1])
        text_same = [c[0] for c in ca] == [c[0] for c in cb]
        diffs = [max(abs(x - y) for x, y in zip(u[1:], v[1:])) * PT2MM for u, v in zip(ca, cb)]
        mx = max(diffs) if diffs else 0.0
        mean = sum(diffs) / len(diffs) if diffs else 0.0
        ok = len(ca) == len(cb) and text_same and mx <= tol
        worst = None
        if diffs and mx > tol:
            i = diffs.index(mx)
            worst = {"index": i, "char": ca[i][0], "orig_mm": [round(v * PT2MM, 2) for v in ca[i][1:]],
                     "color_mm": [round(v * PT2MM, 2) for v in cb[i][1:]]}
        result["pages"].append({"page": p, "chars": [len(ca), len(cb)], "text_same": text_same,
                                "max_mm": round(mx, 4), "mean_mm": round(mean, 4), "same": ok, "worst": worst})
        result["same"] &= ok
    a.close()
    b.close()
    return result


def main():
    ap = argparse.ArgumentParser(description="색칠 전후 글자 위치 비교")
    ap.add_argument("src", help="원본 HWPX")
    ap.add_argument("zones_dir", help="zonemap.py 출력 폴더 (안에 색칠본 full.pdf)")
    ap.add_argument("--pages", type=int, nargs="*", help="비교할 쪽 (1부터). 없으면 전체")
    ap.add_argument("--tol", type=float, default=0.1, help="허용 위치 차이 (mm). 300 DPI 1픽셀 = 0.085mm")
    ap.add_argument("--module-name", default="FilePathCheckerModule")
    args = ap.parse_args()

    src, out = Path(args.src).resolve(), Path(args.zones_dir).resolve()
    color_pdf = out / "full.pdf"
    if not color_pdf.is_file():
        sys.exit(f"색칠본 PDF가 없습니다: {color_pdf} (먼저 zonemap.py 실행)")
    orig_pdf = out / "original.pdf"
    hwp = Hangul(args.module_name)
    try:
        hwp.to_pdf(src, orig_pdf)
    finally:
        hwp.quit()

    r = compare(orig_pdf, color_pdf, args.pages or None, args.tol)
    print(f"전체 쪽 수: 원본 {r['page_count'][0]}, 색칠본 {r['page_count'][1]}")
    for p in r["pages"]:
        mark = "같음" if p["same"] else "다름"
        print(f"  {p['page']}쪽 [{mark}] 글자 {p['chars'][0]}/{p['chars'][1]}, 글자 일치 {p['text_same']}, "
              f"위치 차이 최대 {p['max_mm']}mm, 평균 {p['mean_mm']}mm")
        if p["worst"]:
            print(f"        가장 많이 움직인 글자: {p['worst']}")
    print(f"\n판정: {'배치 같음' if r['same'] else '배치 다름'} (허용 {args.tol}mm)")
    (out / "layout_check.json").write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"→ {out / 'layout_check.json'}")


if __name__ == "__main__":
    main()
