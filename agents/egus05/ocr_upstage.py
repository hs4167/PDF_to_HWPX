"""[3번] 외부 OCR Tool: Upstage Document Parse API + PyMuPDF 하이브리드 전처리기

역할:
  1. Upstage Document Parse API로 PDF의 레이아웃(표 HTML/병합, 다단, 수식, 그림/차트 좌표) 추출
  2. PyMuPDF(fitz)로 디지털 PDF의 정밀 텍스트·글꼴·크기(pt)·색상·좌표(mm) 및 스타일 빈도 추출
  3. 그림/차트 영역을 300 DPI PNG로 크롭해 저장 (HWPX BinData 삽입용)
  4. 결과를 cache/ocr/{doc}.json 에 캐싱하여 2번(CoT 프롬프트) 반복 실험 시 API 재호출 방지

사용법:
  python ocr_upstage.py ../../data/inputs/exam_1.pdf --out cache/ocr/exam_1.json
  python ocr_upstage.py ../../data/inputs/exam_1.pdf --no-upstage   # PyMuPDF 단독 (Ablation용)
"""
from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

try:
    import pymupdf as fitz
except ImportError:
    import fitz

PT_TO_MM = 25.4 / 72.0
MM_TO_HWPUNIT = 283.4645669
UPSTAGE_URL = "https://api.upstage.ai/v1/document-digitization"


def _load_env() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    load_dotenv(repo_root / ".env")
    load_dotenv()


def _rgb_int_to_hex(color_int: int) -> str:
    r = (color_int >> 16) & 0xFF
    g = (color_int >> 8) & 0xFF
    b = color_int & 0xFF
    return f"#{r:02X}{g:02X}{b:02X}"


def extract_pymupdf(pdf_path: Path, page_img_dir: Path | None = None, img_dpi: int = 150) -> dict[str, Any]:
    """PyMuPDF로 페이지 크기(mm/HWPUNIT), 텍스트 스팬(글꼴·크기·굵기·색·좌표), 스타일 요약을 추출."""
    pages_data: list[dict[str, Any]] = []
    style_counter: Counter[tuple[str, float, bool, bool, str]] = Counter()
    page_images: list[str] = []

    with fitz.open(pdf_path) as doc:
        for idx, page in enumerate(doc, start=1):
            rect = page.rect
            w_mm = round(rect.width * PT_TO_MM, 2)
            h_mm = round(rect.height * PT_TO_MM, 2)

            if page_img_dir is not None:
                page_img_dir.mkdir(parents=True, exist_ok=True)
                img_path = page_img_dir / f"page_{idx}.png"
                pix = page.get_pixmap(dpi=img_dpi)
                pix.save(img_path)
                page_images.append(str(img_path))

            raw = page.get_text("dict")
            spans_out: list[dict[str, Any]] = []
            for block in raw.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for sp in line.get("spans", []):
                        text = sp.get("text", "")
                        if not text.strip():
                            continue
                        font = sp.get("font", "")
                        size_pt = round(float(sp.get("size", 10.0)), 1)
                        flags = int(sp.get("flags", 0))
                        bold = bool(flags & 16) or ("bold" in font.lower())
                        italic = bool(flags & 2) or ("italic" in font.lower())
                        color = _rgb_int_to_hex(int(sp.get("color", 0)))
                        x0, y0, x1, y1 = sp["bbox"]
                        bbox_mm = [
                            round(x0 * PT_TO_MM, 2),
                            round(y0 * PT_TO_MM, 2),
                            round(x1 * PT_TO_MM, 2),
                            round(y1 * PT_TO_MM, 2),
                        ]
                        style_counter[(font, size_pt, bold, italic, color)] += len(text.strip())
                        spans_out.append(
                            {
                                "text": text,
                                "font": font,
                                "size_pt": size_pt,
                                "bold": bold,
                                "italic": italic,
                                "color": color,
                                "bbox_mm": bbox_mm,
                            }
                        )

            pages_data.append(
                {
                    "page": idx,
                    "width_mm": w_mm,
                    "height_mm": h_mm,
                    "width_hwpunit": round(w_mm * MM_TO_HWPUNIT),
                    "height_hwpunit": round(h_mm * MM_TO_HWPUNIT),
                    "spans": spans_out,
                }
            )

    style_summary = [
        {
            "font": font,
            "size_pt": size_pt,
            "height_hwpunit": round(size_pt * 100),
            "bold": bold,
            "italic": italic,
            "color": color,
            "char_count": count,
        }
        for (font, size_pt, bold, italic, color), count in style_counter.most_common(25)
    ]

    return {
        "page_count": len(pages_data),
        "pages": pages_data,
        "style_summary": style_summary,
        "page_images": page_images,
    }


def call_upstage_document_parse(
    pdf_path: Path,
    api_key: str | None = None,
    ocr_mode: str = "auto",
    model: str = "document-parse",
    timeout: int = 120,
) -> dict[str, Any]:
    """Upstage Document Parse API 호출."""
    _load_env()
    key = api_key or os.getenv("UPSTAGE_API_KEY")
    if not key:
        raise RuntimeError(
            "UPSTAGE_API_KEY가 설정되지 않았습니다. 저장소 루트의 .env에 UPSTAGE_API_KEY=... 를 추가하세요."
        )

    headers = {"Authorization": f"Bearer {key}"}
    data = {
        "model": model,
        "ocr": ocr_mode,
        "output_formats": json.dumps(["html", "markdown"]),
        "coordinates": "true",
        "chart_recognition": "true",
    }
    with open(pdf_path, "rb") as f:
        files = {"document": (pdf_path.name, f, "application/pdf")}
        resp = requests.post(UPSTAGE_URL, headers=headers, files=files, data=data, timeout=timeout)

    if resp.status_code != 200:
        raise RuntimeError(f"Upstage API 오류 ({resp.status_code}): {resp.text[:500]}")
    return resp.json()


def crop_figures_from_upstage(
    pdf_path: Path,
    upstage_res: dict[str, Any],
    crop_dir: Path,
    dpi: int = 300,
) -> list[dict[str, Any]]:
    """Upstage가 탐지한 figure/chart 영역을 300 DPI PNG로 크롭."""
    cropped: list[dict[str, Any]] = []
    elements = upstage_res.get("elements", [])
    targets = [e for e in elements if e.get("category") in {"figure", "chart"}]
    if not targets:
        return cropped

    crop_dir.mkdir(parents=True, exist_ok=True)
    with fitz.open(pdf_path) as doc:
        for i, elem in enumerate(targets):
            page_no = int(elem.get("page", 1))
            coords = elem.get("coordinates") or []
            if len(coords) < 4 or page_no < 1 or page_no > len(doc):
                continue
            page = doc[page_no - 1]
            xs = [c["x"] for c in coords]
            ys = [c["y"] for c in coords]
            clip = fitz.Rect(
                min(xs) * page.rect.width,
                min(ys) * page.rect.height,
                max(xs) * page.rect.width,
                max(ys) * page.rect.height,
            )
            if clip.width < 2 or clip.height < 2:
                continue
            img_name = f"fig_{i}_{elem.get('category', 'figure')}_p{page_no}.png"
            out_path = crop_dir / img_name
            pix = page.get_pixmap(dpi=dpi, clip=clip)
            pix.save(out_path)
            cropped.append(
                {
                    "id": elem.get("id", i),
                    "category": elem.get("category"),
                    "page": page_no,
                    "path": str(out_path),
                    "filename": img_name,
                    "bbox_mm": [
                        round(clip.x0 * PT_TO_MM, 2),
                        round(clip.y0 * PT_TO_MM, 2),
                        round(clip.x1 * PT_TO_MM, 2),
                        round(clip.y1 * PT_TO_MM, 2),
                    ],
                }
            )
    return cropped


def run_local_ocr(pdf_path: Path, crop_dir: Path, dpi: int = 300) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """무료 로컬 OCR + 벡터 기하 분석:
    pymupdf4llm(RapidOCR) + pdf_geometry(인접 표 병합, 장식 표, 벡터 차트 크롭, 독립 선, 단 수)."""
    import pymupdf4llm
    from pdf_geometry import analyze_pdf_geometry

    md_text = pymupdf4llm.to_markdown(str(pdf_path))
    geom = analyze_pdf_geometry(pdf_path, crop_dir=crop_dir, dpi=dpi)

    local_res = {
        "backend": "local_rapidocr_geometry_v2",
        "markdown": md_text,
        "tables": geom["tables"],
        "decorative_tables": geom["decorative_tables"],
        "lines": geom["lines"],
        "columns": geom["columns"],
    }
    return local_res, geom["figures"]


def run_ocr_pipeline(
    pdf_path: Path,
    cache_dir: Path,
    use_upstage: bool = True,
    force_refresh: bool = False,
    ocr_mode: str = "auto",
    ocr_backend: str = "auto",
) -> dict[str, Any]:
    """캐시를 확인하고, 없으면 PyMuPDF + 벡터 기하 + 수식 실측 + (Upstage 또는 로컬 RapidOCR) 실행 후 저장."""
    from equation_engine import extract_pdf_equations
    from pdf_geometry import analyze_pdf_geometry, detect_underlined_span_keys

    pdf_path = Path(pdf_path).resolve()
    doc_id = pdf_path.stem
    eff_backend = "none" if (not use_upstage and ocr_backend == "auto") else ocr_backend
    doc_cache_dir = Path(cache_dir).resolve() / doc_id
    cache_file = doc_cache_dir / f"ocr_{eff_backend}_v2.json"

    if cache_file.is_file() and not force_refresh:
        return json.loads(cache_file.read_text(encoding="utf-8"))

    pymupdf_data = extract_pymupdf(pdf_path, page_img_dir=doc_cache_dir / "pages")

    # 벡터 밑줄 태깅 (M4a 강조 복원)
    try:
        ul_keys = detect_underlined_span_keys(pdf_path)
        for p in pymupdf_data["pages"]:
            pno = p["page"]
            for sp in p["spans"]:
                b = sp["bbox_mm"]
                sp["underline"] = (pno, round(b[0] * 10), round(b[1] * 10)) in ul_keys
    except Exception:
        pass

    # PDF 내 한컴 수식/PUA 실측 bbox 추출 (Phase 1)
    pdf_equations = extract_pdf_equations(pdf_path)

    upstage_raw = None
    local_ocr_data = None
    cropped_figures: list[dict[str, Any]] = []

    if eff_backend in {"auto", "upstage"}:
        try:
            upstage_raw = call_upstage_document_parse(pdf_path, ocr_mode=ocr_mode)
            cropped_figures = crop_figures_from_upstage(pdf_path, upstage_raw, doc_cache_dir / "figures")
            # Upstage 사용 시에도 벡터 기하 보조 정보(단 수·장식표·독립선) 병행 수집
            geom = analyze_pdf_geometry(pdf_path, crop_dir=doc_cache_dir / "figures_geom")
            local_ocr_data = {
                "backend": "upstage_plus_geometry",
                "markdown": "",
                "tables": geom["tables"],
                "decorative_tables": geom["decorative_tables"],
                "lines": geom["lines"],
                "columns": geom["columns"],
            }
        except Exception as ex:
            if eff_backend == "upstage":
                raise
            print(f"    [OCR] Upstage 사용 불가({str(ex).splitlines()[0][:80]}) → 로컬 RapidOCR+기하 분석으로 자동 전환")
            local_ocr_data, cropped_figures = run_local_ocr(pdf_path, doc_cache_dir / "figures")
    elif eff_backend == "local":
        local_ocr_data, cropped_figures = run_local_ocr(pdf_path, doc_cache_dir / "figures")

    merged = {
        "doc_id": doc_id,
        "pdf_path": str(pdf_path),
        "ocr_backend": eff_backend,
        "use_upstage": upstage_raw is not None,
        "pymupdf": pymupdf_data,
        "pdf_equations": pdf_equations,
        "upstage": {
            "content": (upstage_raw or {}).get("content", {}),
            "elements": (upstage_raw or {}).get("elements", []),
        }
        if upstage_raw
        else None,
        "local_ocr": local_ocr_data,
        "figures": cropped_figures,
    }
    doc_cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    return merged


def extract_layout_shell(ocr_data: dict[str, Any]) -> dict[str, Any]:
    """전처리 실측값 기반 '레이아웃 껍데기' 추출:
    - page (실측 폭·높이·여백 mm)
    - styles.char (c0..cN 실측 글꼴·크기·굵기·색상)
    - styles.para (p_justify, p_left, p_center, p_right — PyMuPDF 실측 줄간격 반영)
    - table_shells (T0..TM — find_tables 실측 bbox, colWidths, rowHeights)
    """
    from hwpx_packager import clean_font_name

    pm = ocr_data["pymupdf"]
    p0 = pm["pages"][0]
    w_mm, h_mm = float(p0["width_mm"]), float(p0["height_mm"])

    # 1) 실측 여백 계산 (1페이지 모든 스팬 기준)
    spans = p0.get("spans") or []
    if spans:
        min_x = min(sp["bbox_mm"][0] for sp in spans)
        min_y = min(sp["bbox_mm"][1] for sp in spans)
        max_x = max(sp["bbox_mm"][2] for sp in spans)
        max_y = max(sp["bbox_mm"][3] for sp in spans)
        left_mg = round(max(5.0, min(40.0, min_x)), 1)
        right_mg = round(max(5.0, min(40.0, w_mm - max_x)), 1)
        top_mg = round(max(5.0, min(40.0, min_y)), 1)
        bottom_mg = round(max(5.0, min(40.0, h_mm - max_y)), 1)
    else:
        left_mg, right_mg, top_mg, bottom_mg = 20.0, 20.0, 20.0, 15.0

    # 2) 실측 줄간격(%) 추정: 같은 x열에서 연속된 줄의 y 간격 / 글자높이(mm)
    ratios: list[float] = []
    sorted_sp = sorted(spans, key=lambda s: (round(s["bbox_mm"][0] / 20.0), s["bbox_mm"][1]))
    for a, b in zip(sorted_sp, sorted_sp[1:]):
        if abs(a["bbox_mm"][0] - b["bbox_mm"][0]) < 8.0:
            dy = b["bbox_mm"][1] - a["bbox_mm"][1]
            sz_mm = float(a.get("size_pt", 10.0)) * PT_TO_MM
            if 0.8 * sz_mm < dy < 2.5 * sz_mm and sz_mm > 0:
                ratios.append((dy / sz_mm) * 100.0)
    if ratios:
        ratios.sort()
        est_ls = int(round(ratios[len(ratios) // 2] / 5.0) * 5)
        est_ls = max(115, min(180, est_ls))
    else:
        est_ls = 150

    # 3) 실측 char 스타일
    char_styles = []
    for i, st in enumerate(pm.get("style_summary", [])[:15]):
        char_styles.append(
            {
                "id": f"c{i}",
                "font": clean_font_name(st["font"]),
                "size": st["size_pt"],
                "bold": st["bold"],
                "italic": st["italic"],
                "underline": False,
                "strike": False,
                "color": st["color"],
            }
        )
    if not char_styles:
        char_styles.append({"id": "c0", "font": "함초롬바탕", "size": 10.0, "bold": False, "italic": False, "color": "#000000"})

    # 4) 실측 기반 para 스타일 프리셋
    para_styles = [
        {"id": "p_justify", "align": "justify", "lineSpacing": est_ls, "indentLeft": 0, "indentFirst": 0, "spaceBefore": 0, "spaceAfter": 0},
        {"id": "p_left", "align": "left", "lineSpacing": est_ls, "indentLeft": 0, "indentFirst": 0, "spaceBefore": 0, "spaceAfter": 0},
        {"id": "p_center", "align": "center", "lineSpacing": est_ls, "indentLeft": 0, "indentFirst": 0, "spaceBefore": 0, "spaceAfter": 0},
        {"id": "p_right", "align": "right", "lineSpacing": est_ls, "indentLeft": 0, "indentFirst": 0, "spaceBefore": 0, "spaceAfter": 0},
        {"id": "p_tight", "align": "left", "lineSpacing": max(115, est_ls - 20), "indentLeft": 0, "indentFirst": 0, "spaceBefore": 0, "spaceAfter": 0},
    ]

    # 5) 표 껍데기 (T0, T1, ...)
    table_shells: dict[str, Any] = {}
    tabs = (ocr_data.get("local_ocr") or {}).get("tables") or []
    for i, tb in enumerate(tabs):
        b = tb["bbox_mm"]
        table_shells[f"T{i}"] = {
            "table_id": f"T{i}",
            "page": tb["page"],
            "bbox": {
                "page": tb["page"],
                "x": b[0],
                "y": b[1],
                "w": round(b[2] - b[0], 2),
                "h": round(b[3] - b[1], 2),
            },
            "row_count": tb["row_count"],
            "col_count": tb["col_count"],
            "colWidths": tb.get("col_widths_mm") or [],
            "rowHeights": tb.get("row_heights_mm") or [],
        }

    return {
        "page": {
            "width": w_mm,
            "height": h_mm,
            "margin": {
                "top": top_mg,
                "bottom": bottom_mg,
                "left": left_mg,
                "right": right_mg,
                "header": round(min(10.0, top_mg * 0.6), 1),
                "footer": round(min(10.0, bottom_mg * 0.6), 1),
            },
        },
        "styles": {"char": char_styles, "para": para_styles},
        "table_shells": table_shells,
    }


def format_ocr_context_for_llm(ocr_data: dict[str, Any], max_spans_per_page: int = 250) -> str:
    """LLM 프롬프트에 넣기 좋은 압축된 하이브리드 OCR 컨텍스트 문자열을 생성."""
    lines: list[str] = []
    pm = ocr_data["pymupdf"]

    lines.append("## 1. 페이지 규격 (PyMuPDF 실측)")
    for p in pm["pages"]:
        lines.append(
            f"- Page {p['page']}: {p['width_mm']}mm × {p['height_mm']}mm "
            f"(HWPUNIT: {p['width_hwpunit']} × {p['height_hwpunit']})"
        )

    lines.append("\n## 2. 문서 주요 글꼴·스타일 빈도 (charPr 공유 설계용)")
    for i, st in enumerate(pm["style_summary"][:15]):
        flags = []
        if st["bold"]:
            flags.append("Bold")
        if st["italic"]:
            flags.append("Italic")
        flag_s = ",".join(flags) if flags else "Regular"
        lines.append(
            f"- S{i}: font=`{st['font']}`, size={st['size_pt']}pt (height={st['height_hwpunit']}), "
            f"{flag_s}, color={st['color']}, chars={st['char_count']}"
        )

    up = ocr_data.get("upstage")
    if up:
        lines.append("\n## 3. Upstage Document Parse 구조화 결과 (표 병합·레이아웃·수식)")
        elems = up.get("elements", [])
        for elem in elems:
            cat = elem.get("category", "unknown")
            pg = elem.get("page", 1)
            coords = elem.get("coordinates") or []
            bbox_s = ""
            if len(coords) >= 4:
                xs = [c["x"] for c in coords]
                ys = [c["y"] for c in coords]
                bbox_s = f" norm_bbox=({min(xs):.3f},{min(ys):.3f},{max(xs):.3f},{max(ys):.3f})"
            html_content = (elem.get("content") or {}).get("html", "").strip()
            md_content = (elem.get("content") or {}).get("markdown", "").strip()
            body = html_content if cat == "table" else (md_content or html_content)
            lines.append(f"### [Elem {elem.get('id')} | p.{pg} | {cat}{bbox_s}]")
            lines.append(body)

    loc = ocr_data.get("local_ocr")
    if loc:
        lines.append("\n## 3. 로컬 OCR + PDF 벡터 기하 분석 결과")
        cols = loc.get("columns") or []
        if cols:
            lines.append("### 3.0 단(Column) 실측 판별")
            for ci in cols:
                lines.append(
                    f"- Page {ci['page']}: `{ci['count']}단` (gap={ci['gap_mm']}mm, split_x={ci['split_x_mm']}mm)"
                )
        md_txt = (loc.get("markdown") or "").strip()
        if md_txt:
            lines.append("\n### 3.1 문서 구조 Markdown")
            lines.append(md_txt[:5000])
        tabs = loc.get("tables") or []
        if tabs:
            lines.append("\n### 3.2 벡터 격자 기반 병합 표 (`tables` — 맞닿은 표는 이미 1개로 병합됨, 쪼개지 마세요!)")
            for tb in tabs:
                m_note = f", {tb['merged_parts']}개 영역 병합됨" if tb.get("merged_parts", 1) > 1 else ""
                lines.append(
                    f"- [{tb.get('table_id', tb['table_index'])} | p.{tb['page']}] "
                    f"{tb['row_count']}행×{tb['col_count']}열{m_note}, bbox_mm={tb['bbox_mm']}, "
                    f"colWidths={tb.get('col_widths_mm')}, rowHeights={tb.get('row_heights_mm')}"
                )
                for r_i, row in enumerate(tb.get("rows", [])[:20]):
                    lines.append(f"  - row {r_i}: {row}")
        decos = loc.get("decorative_tables") or []
        if decos:
            lines.append("\n### 3.3 장식 표 / 번호 박스 후보 (일반 문단이 아니라 1×2 또는 1×1 표로 구현하세요)")
            for dc in decos:
                lines.append(
                    f"- [{dc['deco_id']} | p.{dc['page']} | {dc['kind']}] bbox_mm={dc['bbox_mm']}, "
                    f"colWidths={dc['col_widths_mm']}, h={dc['row_height_mm']}mm, "
                    f"cell0=(fill={dc['cell0_fill']}, text=`{dc['cell0_text']}`), "
                    f"cell1=(bottom_border={dc['has_bottom_border']}, text=`{dc['cell1_text']}`)"
                )
        s_lines = loc.get("lines") or []
        if s_lines:
            lines.append("\n### 3.4 독립 구분선 좌표 (`shapeType: \"line\"`용)")
            for sl in s_lines[:15]:
                lines.append(
                    f"- p.{sl['page']} {sl['orientation']} bbox_mm={sl['bbox_mm']} width={sl['width_mm']}mm color={sl['color']}"
                )

    figs = ocr_data.get("figures") or []
    chart_masks_by_page: dict[int, list[list[float]]] = {}
    if figs:
        lines.append("\n## 4. 크롭된 그림/벡터 차트 파일 목록 (반드시 `{\"type\": \"image\", \"src\": ...}`로 삽입, 차트 내부 라벨 텍스트는 본문에 중복 작성 금지!)")
        for fg in figs:
            in_tbl = f", inside_table={fg['inside_table_id']}" if fg.get("inside_table_id") else ""
            lines.append(
                f"- `{fg['filename']}` (p.{fg['page']}, {fg['category']}, bbox_mm={fg['bbox_mm']}{in_tbl})"
            )
            if fg.get("category") == "chart":
                chart_masks_by_page.setdefault(int(fg["page"]), []).append(fg["bbox_mm"])

    pdf_eqs = ocr_data.get("pdf_equations") or []
    if pdf_eqs:
        lines.append(f"\n## 4.5 감지된 PDF 수식 실측 크기 ({len(pdf_eqs)}개 — 인라인 수식에 `eq_id` 또는 `bbox` 참조 가능)")
        for eq in pdf_eqs[:50]:
            lines.append(f"- `{eq['eq_id']}` p.{eq['page']} bbox_mm={eq['bbox_mm']} ({eq['w_mm']}×{eq['h_mm']}mm)")

    lines.append("\n## 5. PyMuPDF 줄 단위 정밀 텍스트·좌표 (차트 라벨 자동 제외됨)")
    style_idx_map = {
        (s["font"], s["size_pt"], s["bold"], s["italic"], s["color"]): f"S{i}"
        for i, s in enumerate(pm["style_summary"][:15])
    }
    for p in pm["pages"]:
        lines.append(f"### Page {p['page']}")
        c_masks = chart_masks_by_page.get(int(p["page"]), [])
        # 같은 y대(1.5mm 이내)에 인접한 스팬을 줄 단위로 병합해 입력 토큰 대폭 절감
        merged_lines: list[dict[str, Any]] = []
        for sp in p["spans"]:
            b = sp["bbox_mm"]
            # 크롭된 벡터 차트 내부 라벨 텍스트는 본문 스팬에서 제외 (M1 환각 방지)
            cx, cy = (b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0
            if any(m[0] <= cx <= m[2] and m[1] <= cy <= m[3] for m in c_masks):
                continue
            st_key = (sp["font"], sp["size_pt"], sp["bold"], sp["italic"], sp["color"])
            st_code = style_idx_map.get(st_key, f"{sp['size_pt']}pt")
            if sp.get("underline"):
                st_code += "/U"
            if (
                merged_lines
                and abs(merged_lines[-1]["y0"] - b[1]) <= 1.5
                and b[0] - merged_lines[-1]["x1"] <= 15.0
            ):
                cur = merged_lines[-1]
                cur["x1"] = max(cur["x1"], b[2])
                cur["y1"] = max(cur["y1"], b[3])
                sep = "" if (cur["text"].endswith(" ") or sp["text"].startswith(" ")) else " "
                cur["text"] += sep + sp["text"]
                if st_code not in cur["styles"]:
                    cur["styles"].append(st_code)
            else:
                merged_lines.append(
                    {
                        "x0": b[0],
                        "y0": b[1],
                        "x1": b[2],
                        "y1": b[3],
                        "text": sp["text"],
                        "styles": [st_code],
                    }
                )

        max_lines = max(80, max_spans_per_page // 2)
        for ml in merged_lines[:max_lines]:
            st_s = ",".join(ml["styles"][:3])
            lines.append(
                f"  [{ml['x0']:.1f},{ml['y0']:.1f},{ml['x1']:.1f},{ml['y1']:.1f}] ({st_s}) {ml['text']}"
            )
        if len(merged_lines) > max_lines:
            lines.append(f"  ... ({len(merged_lines) - max_lines} lines omitted)")

    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description="Upstage Document Parse + PyMuPDF 하이브리드 OCR")
    ap.add_argument("pdf", help="입력 PDF 경로")
    ap.add_argument("--cache-dir", default=str(Path(__file__).resolve().parent / "cache" / "ocr"))
    ap.add_argument("--no-upstage", action="store_true", help="Upstage API 없이 PyMuPDF만 실행")
    ap.add_argument("--ocr-backend", default="auto", choices=["auto", "local", "upstage", "none"])
    ap.add_argument("--refresh", action="store_true", help="캐시 무시하고 다시 실행")
    ap.add_argument("--ocr-mode", default="auto", choices=["auto", "force"])
    ap.add_argument("--print-context", action="store_true", help="LLM 입력용 텍스트 출력")
    args = ap.parse_args()

    res = run_ocr_pipeline(
        Path(args.pdf),
        Path(args.cache_dir),
        use_upstage=not args.no_upstage,
        force_refresh=args.refresh,
        ocr_mode=args.ocr_mode,
        ocr_backend=args.ocr_backend,
    )
    print(f"완료: {res['doc_id']} (pages={res['pymupdf']['page_count']}, "
          f"upstage_elements={len((res.get('upstage') or {}).get('elements', []))}, "
          f"figures={len(res.get('figures', []))})")
    if args.print_context:
        print("\n" + format_ocr_context_for_llm(res))


if __name__ == "__main__":
    main()
