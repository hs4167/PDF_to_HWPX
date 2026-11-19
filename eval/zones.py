"""색 렌더링 PNG → 요소별 구역 (쪽, 감싸는 상자)

사용법:
    python zones.py test_metrics_color.colors.json out/color --dpi 300
    → out/color/zones.json        요소별 구역
    → out/color/zones_debug.png   구역 상자를 그린 확인용 이미지 (1쪽)

색 판정:
    글자 가장자리는 배경(흰색)과 섞여 연한 색이 된다(안티앨리어싱).
    그래서 픽셀 p를 "색 c와 흰색을 a:(1-a)로 섞은 것"으로 보고,
    p ≈ a·c + (1-a)·흰색 이 가장 잘 맞는 색 c를 찾는다.
    잘 맞고(오차 작음) 진하기 a가 충분할 때만 그 요소의 픽셀로 센다.

필요 패키지: pip install numpy pillow
"""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

WHITE = np.array([255.0, 255.0, 255.0])


def hex2rgb(h):
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=float)


def classify(img: np.ndarray, colors: list, min_alpha=0.35, max_err=20.0):
    """img: H×W×3. 반환: H×W 정수 배열 (-1 = 어느 요소도 아님, i = colors[i])"""
    h, w, _ = img.shape
    px = img.reshape(-1, 3).astype(float)
    label = np.full(px.shape[0], -1, dtype=np.int32)
    ink = np.where(np.abs(px - WHITE).sum(1) > 30)[0]     # 흰 바탕은 건너뜀
    if ink.size == 0:
        return label.reshape(h, w)
    q = WHITE - px[ink]                                     # 흰색에서 얼마나 벗어났나
    best_err = np.full(ink.size, np.inf)
    best_i = np.full(ink.size, -1)
    for i, c in enumerate(colors):
        d = WHITE - c                                       # 순수 색의 방향
        a = np.clip((q @ d) / (d @ d), 0, 1)               # 섞인 비율
        err = np.linalg.norm(q - np.outer(a, d), axis=1)    # 그 비율로 설명되지 않는 차이
        ok = (a >= min_alpha) & (err < best_err)
        best_err[ok], best_i[ok] = err[ok], i
    good = best_err < max_err
    label[ink[good]] = best_i[good]
    return denoise(label.reshape(h, w))


def denoise(lab: np.ndarray, min_same=2) -> np.ndarray:
    """주변 8칸 중 같은 색이 min_same개 미만인 외톨이 픽셀을 지운다.
    (다른 요소 글자 가장자리가 우연히 비슷한 색으로 판정된 경우를 걸러냄)"""
    h, w = lab.shape
    pad = np.pad(lab, 1, constant_values=-1)
    same = np.zeros((h, w), dtype=np.int32)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy or dx:
                same += pad[1 + dy:1 + dy + h, 1 + dx:1 + dx + w] == lab
    out = lab.copy()
    out[(lab >= 0) & (same < min_same)] = -1
    return out


def extract(colors_json: Path, png_dir: Path, dpi=300, min_pixels=20):
    cmap = json.loads(colors_json.read_text(encoding="utf-8"))
    hexes = list(cmap)
    rgb = [hex2rgb(c) for c in hexes]
    mm_per_px = 25.4 / dpi

    zones = {v["eid"]: {"kind": v["kind"], "parent": v["parent"], "color": c, "parts": []}
             for c, v in cmap.items()}
    pages = sorted(png_dir.glob("page_*.png"), key=lambda p: int(p.stem.split("_")[1]))
    first_labels = None
    for pi, png in enumerate(pages, 1):
        img = np.asarray(Image.open(png).convert("RGB"))
        lab = classify(img, rgb)
        if pi == 1:
            first_labels = (png, lab)
        for i, c in enumerate(hexes):
            ys, xs = np.nonzero(lab == i)
            if ys.size < min_pixels:
                continue
            x0, y0, x1, y1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
            zones[cmap[c]["eid"]]["parts"].append({
                "page": pi,
                "bbox_px": [x0, y0, x1, y1],
                "bbox_mm": [round(v * mm_per_px, 2) for v in (x0, y0, x1, y1)],
                "pixels": int(ys.size),
            })

    out = png_dir / "zones.json"
    out.write_text(json.dumps({"dpi": dpi, "zones": zones}, ensure_ascii=False, indent=2), encoding="utf-8")

    if first_labels:                                        # 확인용 그림
        png, lab = first_labels
        im = Image.open(png).convert("RGB")
        dr = ImageDraw.Draw(im)
        for eid, z in zones.items():
            for p in z["parts"]:
                if p["page"] == 1:
                    dr.rectangle(p["bbox_px"], outline=z["color"], width=6)
                    dr.text((p["bbox_px"][0] + 4, p["bbox_px"][1] - 28), eid, fill=z["color"])
        im.save(png_dir / "zones_debug.png")
    return zones, out


# ------------------------------------------------------------------ PDF 방식 (기본)
# 한글 PDF는 색을 벡터 그대로 담는다: 글자 조각(span)의 색, 면·선(drawing)의 채우기·선 색.
# 색이 서로 '정확히' 다르기만 하면 요소 수와 상관없이 한 번 렌더링으로 구역을 뽑을 수 있다
# (exam_1 720개 요소 중 697개가 PDF에서 정확히 같은 색으로 발견, 2026-11-11 확인).

def _rgb_int(c):
    """PyMuPDF 색 (0~1 실수 3개) → 0xRRGGBB"""
    if c is None or len(c) != 3:
        return None
    return (round(c[0] * 255) << 16) | (round(c[1] * 255) << 8) | round(c[2] * 255)


def extract_pdf(colors_json: Path, pdf: Path, out_dir: Path, pages=None, dpi=300):
    """colors_json: colorize 대응표, pdf: 색칠본을 한글로 저장한 PDF
    pages: 평가 쪽 번호 (1부터, None = 전체). 결과의 쪽 번호는 평가 쪽 순서 1, 2, ..."""
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz
    cmap = json.loads(Path(colors_json).read_text(encoding="utf-8"))
    by_rgb = {int(c[1:], 16): (c, v) for c, v in cmap.items()}
    s = dpi / 72.0                                          # PDF 단위(pt) → 픽셀
    zones = {v["eid"]: {"kind": v["kind"], "parent": v["parent"], "color": c, "parts": []}
             for c, v in cmap.items()}
    doc = fitz.open(pdf)
    use = [p for p in pages if p <= doc.page_count] if pages else list(range(1, doc.page_count + 1))
    pic_rgb = {int(c[1:], 16): v["eid"] for c, v in cmap.items() if v["kind"] == "picture"}
    img_color = {}                                          # xref → 그림 색 (한 번만 읽음)

    def image_color(xref):
        if xref not in img_color:
            try:
                import io
                from PIL import Image
                im = Image.open(io.BytesIO(doc.extract_image(xref)["image"])).convert("RGB")
                r_, g_, b_ = max(im.getcolors(im.width * im.height))[1]
                img_color[xref] = (r_ << 16) | (g_ << 8) | b_
            except Exception:
                img_color[xref] = None
        return img_color[xref]

    for k, pno in enumerate(use, 1):
        page = doc[pno - 1]
        boxes = {}                                          # eid → [x0, y0, x1, y1] (pt), 개수
        segs = {}                                           # 선 요소의 끝점 [(x, y), ...] (pt)

        def add(rgb, r, pad=0.0):
            hit = by_rgb.get(rgb)
            if hit is None:
                return
            eid = hit[1]["eid"]
            x0, y0, x1, y1 = r[0] - pad, r[1] - pad, r[2] + pad, r[3] + pad
            if eid in boxes:
                b, n = boxes[eid]
                boxes[eid] = ([min(b[0], x0), min(b[1], y0), max(b[2], x1), max(b[3], y1)], n + 1)
            else:
                boxes[eid] = ([x0, y0, x1, y1], 1)

        for d in page.get_drawings():                       # 면(채우기)과 선(테두리)
            r = d["rect"]
            if d.get("fill") is not None:
                add(_rgb_int(d["fill"]), r)
            if d.get("color") is not None:                  # 선은 굵기 절반만큼 넓혀 넓이 0을 피함
                rgb = _rgb_int(d["color"])
                add(rgb, r, pad=max((d.get("width") or 0) / 2, 0.5))
                hit = by_rgb.get(rgb)
                if hit and hit[1]["kind"] == "line":        # 선은 끝점도 기록 (M7 선 거리)
                    pts = [pt for it in d["items"] if it[0] == "l" for pt in (it[1], it[2])]
                    if pts:
                        segs.setdefault(hit[1]["eid"], []).extend([(pts[0].x, pts[0].y), (pts[-1].x, pts[-1].y)])
        for info in page.get_image_info(xrefs=True):        # 그림: 한 가지 색 PNG로 바꿔 둔 것
            c = image_color(info.get("xref") or 0) if info.get("xref") else None
            if c is None:
                continue
            eid = pic_rgb.get(c)
            if eid is None and pic_rgb:                     # 다시 압축되며 색이 조금 바뀐 경우: 가장 가까운 색 (거리 12 이하)
                cr, cg, cb = c >> 16, (c >> 8) & 255, c & 255
                best = min(pic_rgb, key=lambda q: ((q >> 16) - cr) ** 2 + (((q >> 8) & 255) - cg) ** 2
                           + ((q & 255) - cb) ** 2)
                dist = (((best >> 16) - cr) ** 2 + (((best >> 8) & 255) - cg) ** 2 + ((best & 255) - cb) ** 2) ** 0.5
                eid = pic_rgb[best] if dist <= 12 else None
            if eid is not None:
                c_hex = zones[eid]["color"]
                add(int(c_hex[1:], 16), info["bbox"])
        for b in page.get_text("rawdict")["blocks"]:        # 글자 (수식 글자 포함)
            for line in b.get("lines", []):
                for sp in line["spans"]:
                    add(sp["color"], sp["bbox"])

        for eid, (b, n) in boxes.items():
            px = [int(b[0] * s), int(b[1] * s), int(b[2] * s + 0.999), int(b[3] * s + 0.999)]
            part = {
                "page": k, "bbox_px": px,
                "bbox_mm": [round(v * 25.4 / 72, 2) for v in b],
                "items": n,                                  # 이 쪽에서 이 색으로 그려진 조각 수
            }
            if eid in segs:                                  # 선: 첫 끝점과 마지막 끝점 (mm)
                pts = segs[eid]
                part["ends_mm"] = [[round(pts[0][0] * 25.4 / 72, 3), round(pts[0][1] * 25.4 / 72, 3)],
                                   [round(pts[-1][0] * 25.4 / 72, 3), round(pts[-1][1] * 25.4 / 72, 3)]]
            zones[eid]["parts"].append(part)
    doc.close()
    out = Path(out_dir) / "zones.json"
    out.write_text(json.dumps({"dpi": dpi, "method": "pdf", "pages": use, "zones": zones},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    return zones, out


def main():
    ap = argparse.ArgumentParser(description="색 렌더링 → 요소별 구역")
    ap.add_argument("colors_json")
    ap.add_argument("png_dir")
    ap.add_argument("--dpi", type=int, default=300)
    args = ap.parse_args()
    zones, out = extract(Path(args.colors_json), Path(args.png_dir), args.dpi)
    for eid, z in zones.items():
        parts = "; ".join(f"p{p['page']} {p['bbox_mm']} ({p['pixels']}px)" for p in z["parts"]) or "구역 없음"
        print(f"{eid:4} {z['kind']:10} {parts}")
    print(f"→ {out}")


if __name__ == "__main__":
    main()
