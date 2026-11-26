"""[실험 3] 네이버 CLOVA OCR(General) 결과를 프롬프트용 텍스트로 만든다.

.env: CLOVA_OCR_INVOKE_URL (API Gateway 호출 URL, …/general), CLOVA_OCR_SECRET
- PDF 쪽을 PNG(기본 200 DPI)로 그려 쪽마다 한 번 호출 (multipart: message + file)
- 응답의 boundingPoly(픽셀)를 mm로 바꾸고, lineBreak로 줄을 묶는다
- 표 추출(enableTableDetection)은 도메인 설정에서 켜져 있을 때만 응답에 tables가 온다
- 원본 응답은 agents/sun/cache/ocr/{문서}.json 에 캐시 (다시 호출하지 않음)

단독 실행: python agents/sun/ocr.py exam_1 [--refresh]  → 프롬프트 텍스트를 출력
"""
from __future__ import annotations

import argparse
import json
import os
import time
import uuid
from pathlib import Path

import pymupdf
import requests
from dotenv import load_dotenv

REPO = Path(__file__).resolve().parents[2]
CACHE = Path(__file__).resolve().parent / "cache" / "ocr"
DPI = 200


def _env() -> tuple[str, str]:
    load_dotenv(REPO / ".env")
    url = os.getenv("CLOVA_OCR_INVOKE_URL")
    secret = os.getenv("CLOVA_OCR_SECRET")
    if not url or not secret:
        raise RuntimeError(".env에 CLOVA_OCR_INVOKE_URL, CLOVA_OCR_SECRET이 필요합니다")
    return url, secret


def call_clova(png: bytes, name: str, table: bool = True) -> dict:
    url, secret = _env()
    message = {
        "version": "V2",
        "requestId": str(uuid.uuid4()),
        "timestamp": int(time.time() * 1000),
        "lang": "ko",
        "images": [{"format": "png", "name": name}],
        "enableTableDetection": table,
    }
    for attempt in range(3):
        r = requests.post(
            url,
            headers={"X-OCR-SECRET": secret},
            data={"message": json.dumps(message, ensure_ascii=False)},
            files={"file": (f"{name}.png", png, "image/png")},
            timeout=120,
        )
        if r.status_code == 200:
            return r.json()
        print(f"    [ocr] {name} HTTP {r.status_code}: {r.text[:200]} (시도 {attempt + 1}/3)")
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"CLOVA OCR 호출 실패: {name}")


def run_ocr(pdf_path: Path, refresh: bool = False) -> dict:
    """문서 전체 OCR 원본 응답 {"dpi", "pages": [{"page", "width_mm", "height_mm", "raw"}]}."""
    CACHE.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE / f"{pdf_path.stem}.json"
    if cache_file.is_file() and not refresh:
        return json.loads(cache_file.read_text(encoding="utf-8"))
    out = {"dpi": DPI, "pages": []}
    with pymupdf.open(pdf_path) as doc:
        for i, page in enumerate(doc, start=1):
            pix = page.get_pixmap(dpi=DPI)
            raw = call_clova(pix.tobytes("png"), f"{pdf_path.stem}_p{i}")
            out["pages"].append(
                {
                    "page": i,
                    "width_mm": round(page.rect.width * 25.4 / 72, 1),
                    "height_mm": round(page.rect.height * 25.4 / 72, 1),
                    "px_w": pix.width,
                    "px_h": pix.height,
                    "raw": raw,
                }
            )
            print(f"    [ocr] {pdf_path.stem} {i}쪽 완료")
    cache_file.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def _bbox_mm(vertices: list[dict], dpi: int) -> tuple[float, float, float, float]:
    xs = [v["x"] for v in vertices]
    ys = [v["y"] for v in vertices]
    k = 25.4 / dpi
    return (round(min(xs) * k, 1), round(min(ys) * k, 1), round((max(xs) - min(xs)) * k, 1), round((max(ys) - min(ys)) * k, 1))


def _lines(fields: list[dict], dpi: int) -> list[tuple[str, tuple]]:
    """lineBreak로 글자 조각을 줄로 묶는다 → [(줄 글, (x, y, w, h))]."""
    lines: list[tuple[str, tuple]] = []
    words: list[str] = []
    verts: list[dict] = []
    for f in fields:
        words.append(f.get("inferText", ""))
        verts.extend(f.get("boundingPoly", {}).get("vertices", []))
        if f.get("lineBreak", False):
            lines.append((" ".join(words), _bbox_mm(verts, dpi) if verts else (0, 0, 0, 0)))
            words, verts = [], []
    if words:
        lines.append((" ".join(words), _bbox_mm(verts, dpi) if verts else (0, 0, 0, 0)))
    return lines


def to_prompt_text(ocr: dict) -> str:
    dpi = ocr.get("dpi", DPI)
    parts: list[str] = []
    for p in ocr["pages"]:
        parts.append(f"[{p['page']}쪽] 용지 {p['width_mm']}×{p['height_mm']} mm, 좌표는 (x, y, 너비, 높이) mm")
        img = (p["raw"].get("images") or [{}])[0]
        for text, (x, y, w, h) in _lines(img.get("fields", []), dpi):
            parts.append(f"({x}, {y}, {w}, {h}) {text}")
        for ti, tbl in enumerate(img.get("tables", []) or [], start=1):
            tv = tbl.get("boundingPoly", {}).get("vertices")
            where = f" 위치 {_bbox_mm(tv, dpi)}" if tv else ""
            parts.append(f"[표 {ti}]{where}")
            for c in tbl.get("cells", []):
                words = [
                    w.get("inferText", "")
                    for line in c.get("cellTextLines", [])
                    for w in line.get("cellWords", [])
                ]
                span = ""
                if c.get("rowSpan", 1) > 1 or c.get("columnSpan", 1) > 1:
                    span = f" 병합 {c.get('rowSpan', 1)}행×{c.get('columnSpan', 1)}열"
                parts.append(f"  칸(행{c.get('rowIndex')}, 열{c.get('columnIndex')}){span}: {' '.join(words)}")
        parts.append("")
    return "\n".join(parts).strip()


def ocr_context(pdf_path: Path, refresh: bool = False) -> str:
    return to_prompt_text(run_ocr(pdf_path, refresh=refresh))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("doc")
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    print(ocr_context(REPO / "data" / "inputs" / f"{a.doc}.pdf", refresh=a.refresh))
