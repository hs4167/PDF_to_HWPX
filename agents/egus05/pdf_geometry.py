"""[Phase 2] PDF 벡터 기하 분석기 (Deterministic Geometry Engine — Zero GT)

PyMuPDF의 벡터 드로잉(get_drawings), 표(find_tables), 이미지(get_images), 텍스트 좌표를 결합해
PDF에서 0.1mm 단위로 결정론적 추출 가능한 모든 물리 구조를 뽑아냅니다:
  1. 인접 표 자동 병합 (resume_0처럼 세로로 맞닿은 격자 표가 여러 개로 쪼개지는 현상 방지)
  2. 한글 장식 표 / 번호 박스 탐지 (report_0의 파란 번호 박스+밑줄, exam_1의 1칸짜리 표)
  3. 벡터 차트/그림 영역 클러스터링 + 300 DPI PNG 자동 크롭 (원형/막대 차트 등)
     + 차트 영역 내부 라벨 텍스트 제외 마스크 제공
  4. 벡터 밑줄(underline) 스팬 감지 (M4a 강조 F1 보강)
  5. 1단/2단 수직 거터(gutter) 자동 실측
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

try:
    import pymupdf as fitz
except ImportError:
    import fitz

PT_TO_MM = 25.4 / 72.0


def _rgb_tuple_to_hex(rgb: tuple | list | None) -> str | None:
    if not rgb or len(rgb) < 3:
        return None
    r, g, b = [max(0, min(255, int(round(float(c) * 255)))) for c in rgb[:3]]
    return f"#{r:02X}{g:02X}{b:02X}"


def _is_white_or_none(hex_col: str | None) -> bool:
    if not hex_col:
        return True
    h = hex_col.upper()
    if h in {"#FFFFFF", "#FEFEFE", "#FDFDFD", "#FCFCFC"}:
        return True
    try:
        r, g, b = int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)
        return r >= 248 and g >= 248 and b >= 248
    except Exception:
        return False


def _rect_iou_x(a: list[float], b: list[float]) -> float:
    inter = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    union = max(a[2], b[2]) - min(a[0], b[0])
    return inter / union if union > 0 else 0.0


def _rect_intersects(a: list[float], b: list[float], pad: float = 0.0) -> bool:
    return not (
        a[2] + pad < b[0] or b[2] + pad < a[0] or a[3] + pad < b[1] or b[3] + pad < a[1]
    )


def _point_in_rect(x: float, y: float, r: list[float], pad: float = 0.5) -> bool:
    return (r[0] - pad) <= x <= (r[2] + pad) and (r[1] - pad) <= y <= (r[3] + pad)


def _extract_table_grid_info(tab, page_no: int, t_idx: int) -> dict[str, Any]:
    x0, y0, x1, y1 = tab.bbox
    bbox_mm = [
        round(x0 * PT_TO_MM, 2),
        round(y0 * PT_TO_MM, 2),
        round(x1 * PT_TO_MM, 2),
        round(y1 * PT_TO_MM, 2),
    ]
    row_heights_mm: list[float] = []
    for r_obj in getattr(tab, "rows", []) or []:
        rb = getattr(r_obj, "bbox", None)
        if rb is not None:
            row_heights_mm.append(round(max(2.0, (rb[3] - rb[1]) * PT_TO_MM), 2))
    if not row_heights_mm and tab.row_count > 0:
        avg_h = round(((y1 - y0) * PT_TO_MM) / tab.row_count, 2)
        row_heights_mm = [avg_h] * tab.row_count

    # 각 열 경계 x좌표를 모든 행의 non-None 셀에서 수집해 정확한 colWidths 산출
    x_edges: list[float] = [x0 * PT_TO_MM, x1 * PT_TO_MM]
    for r_obj in getattr(tab, "rows", []) or []:
        for cell in getattr(r_obj, "cells", []) or []:
            if cell is not None:
                x_edges.append(cell[0] * PT_TO_MM)
                x_edges.append(cell[2] * PT_TO_MM)
    x_edges.sort()
    uniq_x: list[float] = []
    for xv in x_edges:
        if not uniq_x or abs(xv - uniq_x[-1]) > 1.2:
            uniq_x.append(xv)
    if len(uniq_x) >= 2:
        col_widths_mm = [round(uniq_x[i + 1] - uniq_x[i], 2) for i in range(len(uniq_x) - 1)]
    elif tab.col_count > 0:
        avg_w = round(((x1 - x0) * PT_TO_MM) / tab.col_count, 2)
        col_widths_mm = [avg_w] * tab.col_count
    else:
        col_widths_mm = [round((x1 - x0) * PT_TO_MM, 2)]

    return {
        "page": page_no,
        "table_index": t_idx,
        "bbox_mm": bbox_mm,
        "row_count": tab.row_count,
        "col_count": len(col_widths_mm),
        "col_widths_mm": col_widths_mm,
        "row_heights_mm": row_heights_mm,
        "rows": tab.extract(),
    }


def merge_adjacent_tables(tables: list[dict[str, Any]], gap_mm: float = 2.0) -> list[dict[str, Any]]:
    """같은 쪽에서 세로로 맞닿아 있고 좌우 x범위가 85% 이상 일치하는 표를 단일 표로 병합.
    (이력서 등 단일 거대 양식 표가 여러 조각으로 분리되는 현상 방지)"""
    if len(tables) <= 1:
        return tables

    by_page: dict[int, list[dict[str, Any]]] = {}
    for t in tables:
        by_page.setdefault(t["page"], []).append(t)

    merged_all: list[dict[str, Any]] = []
    for pg in sorted(by_page):
        pg_tabs = sorted(by_page[pg], key=lambda t: (t["bbox_mm"][1], t["bbox_mm"][0]))
        acc: list[dict[str, Any]] = []
        for tb in pg_tabs:
            if acc:
                prev = acc[-1]
                v_gap = tb["bbox_mm"][1] - prev["bbox_mm"][3]
                x_iou = _rect_iou_x(prev["bbox_mm"], tb["bbox_mm"])
                # 세로 간격 2mm 이내 + 좌우 폭 85% 이상 일치 → 단일 표로 병합
                if -1.5 <= v_gap <= gap_mm and x_iou >= 0.85:
                    prev["bbox_mm"] = [
                        round(min(prev["bbox_mm"][0], tb["bbox_mm"][0]), 2),
                        round(min(prev["bbox_mm"][1], tb["bbox_mm"][1]), 2),
                        round(max(prev["bbox_mm"][2], tb["bbox_mm"][2]), 2),
                        round(max(prev["bbox_mm"][3], tb["bbox_mm"][3]), 2),
                    ]
                    prev["row_count"] += tb["row_count"]
                    prev["row_heights_mm"].extend(tb["row_heights_mm"])
                    prev["rows"].extend(tb["rows"])
                    prev["merged_parts"] = prev.get("merged_parts", 1) + 1
                    continue
            acc.append(tb)
        for idx, tb in enumerate(acc):
            tb["table_index"] = idx
            tb["table_id"] = f"T_p{pg}_{idx}"
        merged_all.extend(acc)
    return merged_all


def _detect_vector_charts_on_page(
    page,
    page_no: int,
    drawings: list[dict[str, Any]],
    tables_on_page: list[dict[str, Any]],
    crop_dir: Path,
    dpi: int = 300,
) -> list[dict[str, Any]]:
    """임베디드 비트맵이 아닌 '벡터 차트/그래프' 영역을 클러스터링해 300 DPI PNG로 크롭.
    판별 기준: 곡선('c'/'qu')이 포함되거나 유색 채우기(fill)가 3개 이상 밀집된 영역 (면적 >= 20×15mm)."""
    candidates: list[dict[str, Any]] = []
    for dr in drawings:
        rect = dr.get("rect")
        if rect is None:
            continue
        x0, y0, x1, y1 = rect.x0 * PT_TO_MM, rect.y0 * PT_TO_MM, rect.x1 * PT_TO_MM, rect.y1 * PT_TO_MM
        w, h = x1 - x0, y1 - y0
        if w < 0.5 and h < 0.5:
            continue
        # 페이지 전체 테두리 제외
        if w > page.rect.width * PT_TO_MM * 0.85 and h > page.rect.height * PT_TO_MM * 0.85:
            continue
        fill_hex = _rgb_tuple_to_hex(dr.get("fill"))
        items = dr.get("items") or []
        has_curve = any(it[0] in ("c", "qu") for it in items)
        is_colored_fill = not _is_white_or_none(fill_hex)
        if has_curve or (is_colored_fill and w >= 1.5 and h >= 1.5 and w <= 120.0 and h <= 120.0):
            candidates.append(
                {
                    "bbox": [x0, y0, x1, y1],
                    "fill": fill_hex,
                    "has_curve": has_curve,
                }
            )

    if len(candidates) < 3:
        return []

    # 거리 8mm 이내 인접 벡터 그래픽 클러스터링
    n = len(candidates)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for i in range(n):
        for j in range(i + 1, n):
            if _rect_intersects(candidates[i]["bbox"], candidates[j]["bbox"], pad=8.0):
                union(i, j)

    groups: dict[int, list[dict[str, Any]]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(candidates[i])

    charts: list[dict[str, Any]] = []
    for g_idx, grp in enumerate(groups.values()):
        uniq_colors = {c["fill"] for c in grp if c["fill"] and not _is_white_or_none(c["fill"])}
        curve_cnt = sum(1 for c in grp if c["has_curve"])
        x0 = min(c["bbox"][0] for c in grp)
        y0 = min(c["bbox"][1] for c in grp)
        x1 = max(c["bbox"][2] for c in grp)
        y1 = max(c["bbox"][3] for c in grp)
        w, h = x1 - x0, y1 - y0
        # 차트 판정: 최소 20mm×15mm 이상이고 (유색 2종 이상 + 곡선 존재) 또는 유색 3종 이상
        if w >= 20.0 and h >= 15.0 and ((len(uniq_colors) >= 2 and curve_cnt >= 2) or len(uniq_colors) >= 3):
            # 차트 라벨/범례 포함을 위해 상하좌우 소폭 확장 (단, 페이지 경계 및 표 셀 경계 내)
            pad_x, pad_y = 4.0, 4.0
            cx0 = max(0.0, x0 - pad_x)
            cy0 = max(0.0, y0 - pad_y)
            cx1 = min(page.rect.width * PT_TO_MM, x1 + pad_x)
            cy1 = min(page.rect.height * PT_TO_MM, y1 + pad_y)
            clip = fitz.Rect(cx0 / PT_TO_MM, cy0 / PT_TO_MM, cx1 / PT_TO_MM, cy1 / PT_TO_MM)
            crop_dir.mkdir(parents=True, exist_ok=True)
            img_name = f"vec_chart_p{page_no}_{g_idx}.png"
            out_path = crop_dir / img_name
            page.get_pixmap(dpi=dpi, clip=clip).save(out_path)

            # 표 내부에 속하는지 확인 (예: report_0 표 우측 병합 셀 안 차트)
            inside_table_id = None
            for tb in tables_on_page:
                if _rect_intersects([cx0, cy0, cx1, cy1], tb["bbox_mm"], pad=-1.0):
                    inside_table_id = tb.get("table_id")
                    break

            charts.append(
                {
                    "id": f"vec_chart_p{page_no}_{g_idx}",
                    "category": "chart",
                    "page": page_no,
                    "path": str(out_path),
                    "filename": img_name,
                    "bbox_mm": [round(cx0, 2), round(cy0, 2), round(cx1, 2), round(cy1, 2)],
                    "inside_table_id": inside_table_id,
                    "color_count": len(uniq_colors),
                }
            )
    return charts


def _detect_decorative_tables_on_page(
    page,
    page_no: int,
    drawings: list[dict[str, Any]],
    tables_on_page: list[dict[str, Any]],
    charts_on_page: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """한글 공문서/보고서/시험지의 '장식 표'(번호 박스 Ⅰ/Ⅱ + 밑줄, 상단 배너, 1칸짜리 박스 표) 탐지."""
    deco_boxes: list[dict[str, Any]] = []
    # 1) 표·차트 밖에 있는 유색 사각형 또는 테두리 사각형 수집
    colored_rects: list[dict[str, Any]] = []
    horiz_lines: list[dict[str, Any]] = []
    for dr in drawings:
        rect = dr.get("rect")
        if rect is None:
            continue
        b = [rect.x0 * PT_TO_MM, rect.y0 * PT_TO_MM, rect.x1 * PT_TO_MM, rect.y1 * PT_TO_MM]
        w, h = b[2] - b[0], b[3] - b[1]
        if any(_rect_intersects(b, tb["bbox_mm"], pad=0.5) for tb in tables_on_page):
            continue
        if any(_rect_intersects(b, ch["bbox_mm"], pad=0.5) for ch in charts_on_page):
            continue
        fill_hex = _rgb_tuple_to_hex(dr.get("fill"))
        stroke_hex = _rgb_tuple_to_hex(dr.get("color"))
        if h <= 1.2 and w >= 12.0:
            horiz_lines.append({"bbox": b, "color": stroke_hex or fill_hex or "#000000"})
        elif not _is_white_or_none(fill_hex) and 4.0 <= w <= 180.0 and 4.0 <= h <= 25.0:
            colored_rects.append({"bbox": b, "fill": fill_hex})

    # 텍스트 줄 추출
    text_lines: list[dict[str, Any]] = []
    for blk in page.get_text("dict").get("blocks", []):
        if blk.get("type") != 0:
            continue
        for ln in blk.get("lines", []):
            txt = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
            if not txt:
                continue
            x0, y0, x1, y1 = ln["bbox"]
            text_lines.append({"text": txt, "bbox": [x0 * PT_TO_MM, y0 * PT_TO_MM, x1 * PT_TO_MM, y1 * PT_TO_MM]})

    for idx, cr in enumerate(colored_rects):
        b = cr["bbox"]
        w, h = b[2] - b[0], b[3] - b[1]
        # 박스 내부 텍스트
        in_txts = [
            tl["text"]
            for tl in text_lines
            if _point_in_rect((tl["bbox"][0] + tl["bbox"][2]) / 2, (tl["bbox"][1] + tl["bbox"][3]) / 2, b, pad=1.0)
        ]
        # 작은 번호 박스(4~18mm 폭) 오른쪽에 같은 높이의 제목 텍스트 + 밑줄이 있으면 1×2 장식 표!
        if 4.0 <= w <= 18.0 and 4.5 <= h <= 12.0 and in_txts:
            right_txts = [
                tl
                for tl in text_lines
                if tl["bbox"][0] >= b[2] - 1.0
                and tl["bbox"][0] <= b[2] + 15.0
                and abs(((tl["bbox"][1] + tl["bbox"][3]) / 2) - ((b[1] + b[3]) / 2)) <= 4.0
            ]
            if right_txts:
                rt = right_txts[0]
                # 오른쪽에 이어지는 밑줄 확인
                under_line = next(
                    (
                        hl
                        for hl in horiz_lines
                        if hl["bbox"][0] >= b[0] - 2.0
                        and hl["bbox"][0] <= b[2] + 5.0
                        and abs(hl["bbox"][1] - b[3]) <= 2.5
                    ),
                    None,
                )
                end_x = max(rt["bbox"][2] + 4.0, under_line["bbox"][2] if under_line else rt["bbox"][2] + 4.0)
                deco_boxes.append(
                    {
                        "deco_id": f"DECO_p{page_no}_{idx}",
                        "kind": "heading_1x2_table",
                        "page": page_no,
                        "bbox_mm": [round(b[0], 2), round(b[1], 2), round(end_x, 2), round(b[3], 2)],
                        "col_widths_mm": [round(w, 2), round(max(10.0, end_x - b[2]), 2)],
                        "row_height_mm": round(h, 2),
                        "cell0_fill": cr["fill"],
                        "cell0_text": " ".join(in_txts),
                        "cell1_text": rt["text"],
                        "has_bottom_border": under_line is not None,
                    }
                )
    return deco_boxes


def _detect_columns_on_page(page) -> dict[str, Any]:
    """페이지 텍스트의 x좌표 히스토그램으로 1단/2단 여부 및 중앙 거터(gap) 실측."""
    w_mm = page.rect.width * PT_TO_MM
    spans = []
    for blk in page.get_text("dict").get("blocks", []):
        if blk.get("type") != 0:
            continue
        for ln in blk.get("lines", []):
            for sp in ln.get("spans", []):
                if (sp.get("text") or "").strip():
                    x0, y0, x1, y1 = sp["bbox"]
                    spans.append((x0 * PT_TO_MM, x1 * PT_TO_MM))
    if len(spans) < 10:
        return {"count": 1, "gap_mm": 0.0, "split_x_mm": round(w_mm / 2.0, 1)}

    # 중앙 42% ~ 58% 구간을 가로지르는 스팬 비율 확인
    mid_l, mid_r = w_mm * 0.44, w_mm * 0.56
    left_cnt = sum(1 for x0, x1 in spans if x1 <= w_mm * 0.52)
    right_cnt = sum(1 for x0, x1 in spans if x0 >= w_mm * 0.48)
    cross_cnt = sum(1 for x0, x1 in spans if x0 < mid_l and x1 > mid_r)

    if left_cnt >= 5 and right_cnt >= 5 and (cross_cnt / len(spans)) <= 0.12:
        left_max_x = max((x1 for x0, x1 in spans if x1 <= w_mm * 0.52), default=w_mm * 0.47)
        right_min_x = min((x0 for x0, x1 in spans if x0 >= w_mm * 0.48), default=w_mm * 0.53)
        gap_mm = round(max(3.0, right_min_x - left_max_x), 1)
        return {"count": 2, "gap_mm": gap_mm, "split_x_mm": round((left_max_x + right_min_x) / 2.0, 1)}

    return {"count": 1, "gap_mm": 0.0, "split_x_mm": round(w_mm / 2.0, 1)}


def _detect_standalone_lines(
    page,
    page_no: int,
    drawings: list[dict[str, Any]],
    tables_on_page: list[dict[str, Any]],
    charts_on_page: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """표/차트 밖에 존재하는 독립 구분선(수평/수직 직선) 좌표 추출 (M7 line dist<=5mm 대응)."""
    lines_out: list[dict[str, Any]] = []
    for dr in drawings:
        rect = dr.get("rect")
        if rect is None:
            continue
        b = [rect.x0 * PT_TO_MM, rect.y0 * PT_TO_MM, rect.x1 * PT_TO_MM, rect.y1 * PT_TO_MM]
        w, h = b[2] - b[0], b[3] - b[1]
        is_horiz = h <= 1.0 and w >= 15.0
        is_vert = w <= 1.0 and h >= 25.0
        if not (is_horiz or is_vert):
            continue
        if any(_rect_intersects(b, tb["bbox_mm"], pad=1.0) for tb in tables_on_page):
            continue
        if any(_rect_intersects(b, ch["bbox_mm"], pad=1.0) for ch in charts_on_page):
            continue
        stroke_hex = _rgb_tuple_to_hex(dr.get("color")) or _rgb_tuple_to_hex(dr.get("fill")) or "#000000"
        lw_pt = float(dr.get("width") or 0.35)
        lines_out.append(
            {
                "page": page_no,
                "orientation": "horizontal" if is_horiz else "vertical",
                "bbox_mm": [round(v, 2) for v in b],
                "width_mm": round(max(0.1, lw_pt * PT_TO_MM), 2),
                "color": stroke_hex,
            }
        )
    return lines_out[:30]


def detect_underlined_span_keys(pdf_path: Path) -> set[tuple[int, int, int]]:
    """텍스트 스팬 바로 아래(y1 ± 1.0mm)에 얇은 가로 선분이 있으면 밑줄 스팬 좌표 키 반환."""
    underlined: set[tuple[int, int, int]] = set()
    with fitz.open(pdf_path) as doc:
        for page_no, page in enumerate(doc, start=1):
            h_lines: list[list[float]] = []
            for dr in page.get_drawings():
                rect = dr.get("rect")
                if rect is None:
                    continue
                b = [rect.x0 * PT_TO_MM, rect.y0 * PT_TO_MM, rect.x1 * PT_TO_MM, rect.y1 * PT_TO_MM]
                if (b[3] - b[1]) <= 0.6 and (b[2] - b[0]) >= 3.0:
                    h_lines.append(b)
            if not h_lines:
                continue
            for blk in page.get_text("dict").get("blocks", []):
                if blk.get("type") != 0:
                    continue
                for ln in blk.get("lines", []):
                    for sp in ln.get("spans", []):
                        if not (sp.get("text") or "").strip():
                            continue
                        x0, y0, x1, y1 = [v * PT_TO_MM for v in sp["bbox"]]
                        for hl in h_lines:
                            if abs(hl[1] - y1) <= 1.0 and hl[0] <= x0 + 1.5 and hl[2] >= x1 - 1.5:
                                underlined.add((page_no, round(x0 * 10), round(y0 * 10)))
                                break
    return underlined


def analyze_pdf_geometry(pdf_path: Path, crop_dir: Path, dpi: int = 300) -> dict[str, Any]:
    """PDF 전체 페이지의 벡터 기하 구조(병합 표, 장식 표, 벡터 차트 크롭, 독립 선, 단 수)를 종합 분석."""
    raw_tables: list[dict[str, Any]] = []
    all_figures: list[dict[str, Any]] = []
    all_deco_tables: list[dict[str, Any]] = []
    all_lines: list[dict[str, Any]] = []
    page_columns: list[dict[str, Any]] = []
    seen_xrefs: set[int] = set()

    with fitz.open(pdf_path) as doc:
        # 1단계: 표 추출 + 인접 표 병합
        for page_no, page in enumerate(doc, start=1):
            try:
                tf = page.find_tables()
                for t_idx, tab in enumerate(tf.tables):
                    raw_tables.append(_extract_table_grid_info(tab, page_no, t_idx))
            except Exception:
                pass
        merged_tables = merge_adjacent_tables(raw_tables)

        # 2단계: 페이지별 벡터 드로잉 분석 (차트 크롭, 임베디드 이미지 크롭, 장식 표, 독립 선, 단 수)
        for page_no, page in enumerate(doc, start=1):
            drawings = page.get_drawings()
            pg_tables = [t for t in merged_tables if t["page"] == page_no]

            # 임베디드 비트맵 이미지 크롭
            for img_info in page.get_images(full=True):
                xref = int(img_info[0])
                if xref in seen_xrefs:
                    continue
                for r_idx, rect in enumerate(page.get_image_rects(xref)):
                    if rect.width < 10 or rect.height < 10:
                        continue
                    seen_xrefs.add(xref)
                    crop_dir.mkdir(parents=True, exist_ok=True)
                    img_name = f"local_fig_p{page_no}_{xref}_{r_idx}.png"
                    out_path = crop_dir / img_name
                    page.get_pixmap(dpi=dpi, clip=rect).save(out_path)
                    bbox_mm = [
                        round(rect.x0 * PT_TO_MM, 2),
                        round(rect.y0 * PT_TO_MM, 2),
                        round(rect.x1 * PT_TO_MM, 2),
                        round(rect.y1 * PT_TO_MM, 2),
                    ]
                    inside_tid = next(
                        (tb.get("table_id") or tb.get("id") for tb in pg_tables if _rect_intersects(bbox_mm, tb["bbox_mm"], pad=-1.0)),
                        None,
                    )
                    all_figures.append(
                        {
                            "id": f"img_p{page_no}_{xref}_{r_idx}",
                            "category": "figure",
                            "page": page_no,
                            "path": str(out_path),
                            "filename": img_name,
                            "bbox_mm": bbox_mm,
                            "inside_table_id": inside_tid,
                        }
                    )

            # 벡터 차트 탐지 및 크롭
            vec_charts = _detect_vector_charts_on_page(page, page_no, drawings, pg_tables, crop_dir, dpi=dpi)
            all_figures.extend(vec_charts)

            pg_figs = [f for f in all_figures if f["page"] == page_no]
            all_deco_tables.extend(
                _detect_decorative_tables_on_page(page, page_no, drawings, pg_tables, pg_figs)
            )
            all_lines.extend(_detect_standalone_lines(page, page_no, drawings, pg_tables, pg_figs))
            col_info = _detect_columns_on_page(page)
            col_info["page"] = page_no
            page_columns.append(col_info)

    return {
        "tables": merged_tables,
        "decorative_tables": all_deco_tables,
        "figures": all_figures,
        "lines": all_lines,
        "columns": page_columns,
    }
