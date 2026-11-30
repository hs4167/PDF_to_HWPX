"""시각적 좌표 그리드 오버레이 + 결정론적 JSON 골격(Skeleton Frame) 생성기.

LOW 등 경량 모델이 좌표·컨테이너(`textbox`/`table`/`line`) 선택을 놓쳐
세로 밀림·IoU 매칭 실패가 발생하는 문제를 줄이기 위해:
  1) 페이지 이미지 위에 mm 단위 그리드와 기하 요소 ID(`[BOX_0]`, `[TBL_0]`, `[LINE_0]`, `[FIG_0]`)를 오버레이하고
  2) `pdf_geometry` 실측 좌표를 담은 JSON 골격 틀(Skeleton Frame)을 프롬프트에 함께 제공합니다.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont


def _bbox_from_mm(b: list[float], page: int) -> dict[str, Any]:
    x0, y0, x1, y1 = [float(v) for v in b]
    return {
        "page": int(page),
        "x": round(x0, 2),
        "y": round(y0, 2),
        "w": round(max(0.2, x1 - x0), 2),
        "h": round(max(0.2, y1 - y0), 2),
    }


def _load_font(size: int = 16) -> ImageFont.ImageFont:
    for path in (
        "C:/Windows/Fonts/malgunbd.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    return ImageFont.load_default()


def draw_grid_overlay_images(
    page_images: list[Path],
    ocr_data: dict[str, Any],
    out_dir: Path,
) -> list[Path]:
    """페이지 PNG 위에 10/20mm 좌표 그리드와 [BOX_i]/[TBL_i]/[LINE_i]/[FIG_i] 라벨을 그려 저장."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pages_meta = (ocr_data.get("pymupdf") or {}).get("pages") or []
    geom = ocr_data.get("geometry") or {}
    tables = geom.get("tables") or []
    decos = geom.get("decorative_tables") or []
    lines = geom.get("lines") or []
    figs = [f for f in (geom.get("figures") or []) if not f.get("inside_table_id")]

    font_grid = _load_font(15)
    font_tag = _load_font(17)
    out_paths: list[Path] = []

    for idx, img_path in enumerate(page_images):
        pno = idx + 1
        pmeta = pages_meta[idx] if idx < len(pages_meta) else {}
        w_mm = float(pmeta.get("width_mm") or 210.0)
        h_mm = float(pmeta.get("height_mm") or 297.0)

        base = Image.open(img_path).convert("RGBA")
        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        px_w, px_h = base.size
        sx = px_w / w_mm
        sy = px_h / h_mm

        # 10mm 보조 눈금 & 20mm 주 눈금
        x_mm = 10
        while x_mm < w_mm:
            x_px = int(round(x_mm * sx))
            is_major = (x_mm % 20 == 0)
            col = (30, 110, 220, 75) if is_major else (30, 110, 220, 30)
            draw.line([(x_px, 0), (x_px, px_h)], fill=col, width=2 if is_major else 1)
            if is_major:
                draw.rectangle([x_px + 2, 2, x_px + 34, 20], fill=(255, 255, 255, 200))
                draw.text((x_px + 4, 3), str(x_mm), fill=(15, 70, 170, 230), font=font_grid)
            x_mm += 10

        y_mm = 10
        while y_mm < h_mm:
            y_px = int(round(y_mm * sy))
            is_major = (y_mm % 20 == 0)
            col = (30, 110, 220, 75) if is_major else (30, 110, 220, 30)
            draw.line([(0, y_px), (px_w, y_px)], fill=col, width=2 if is_major else 1)
            if is_major:
                draw.rectangle([2, y_px + 2, 36, y_px + 20], fill=(255, 255, 255, 200))
                draw.text((4, y_px + 3), str(y_mm), fill=(15, 70, 170, 230), font=font_grid)
            y_mm += 10

        def _draw_box(b_mm: list[float], label: str, stroke: tuple[int, int, int, int]) -> None:
            x0, y0, x1, y1 = [float(v) for v in b_mm]
            rx0, ry0 = int(round(x0 * sx)), int(round(y0 * sy))
            rx1, ry1 = int(round(x1 * sx)), int(round(y1 * sy))
            draw.rectangle([rx0, ry0, max(rx0 + 2, rx1), max(ry0 + 2, ry1)], outline=stroke, width=3)
            tw = len(label) * 10 + 10
            ty = max(0, ry0 - 20)
            draw.rectangle([rx0, ty, rx0 + tw, ty + 20], fill=(stroke[0], stroke[1], stroke[2], 210))
            draw.text((rx0 + 4, ty + 2), label, fill=(255, 255, 255, 255), font=font_tag)

        for ti, tb in enumerate(tables):
            if int(tb.get("page", 1)) == pno and tb.get("bbox_mm"):
                _draw_box(tb["bbox_mm"], f"TBL_{ti}", (16, 150, 72, 200))

        for bi, dc in enumerate(decos):
            if int(dc.get("page", 1)) == pno and dc.get("bbox_mm"):
                _draw_box(dc["bbox_mm"], f"BOX_{bi}", (230, 110, 10, 210))

        for li, ln in enumerate(lines):
            if int(ln.get("page", 1)) == pno and ln.get("bbox_mm"):
                _draw_box(ln["bbox_mm"], f"LINE_{li}", (200, 30, 160, 210))

        for fi, fg in enumerate(figs):
            if int(fg.get("page", 1)) == pno and fg.get("bbox_mm"):
                _draw_box(fg["bbox_mm"], f"FIG_{fi}", (110, 50, 210, 210))

        merged = Image.alpha_composite(base, overlay).convert("RGB")
        out_p = out_dir / f"{img_path.stem}_grid_p{pno}.png"
        merged.save(out_p)
        out_paths.append(out_p)

    return out_paths


def build_skeleton_frame(ocr_data: dict[str, Any]) -> dict[str, Any]:
    """PyMuPDF + pdf_geometry 실측 좌표로 JSON v0.1 골격(Skeleton Frame) 생성."""
    pym = ocr_data.get("pymupdf") or {}
    pages_meta = pym.get("pages") or []
    p0 = pages_meta[0] if pages_meta else {}
    w_mm = round(float(p0.get("width_mm") or 210.0), 1)
    h_mm = round(float(p0.get("height_mm") or 297.0), 1)

    geom = ocr_data.get("geometry") or {}
    cols_list = geom.get("columns") or []
    c0 = cols_list[0] if cols_list else {}
    col_cnt = max(1, int(c0.get("count", 1)))
    col_gap = round(float(c0.get("gap_mm", 4.0) or 4.0), 1)

    lines = geom.get("lines") or []
    has_mid_col_line = False
    mid_x = w_mm / 2.0
    if col_cnt > 1:
        for ln in lines:
            b = ln.get("bbox_mm") or [0, 0, 0, 0]
            cx = (b[0] + b[2]) / 2.0
            lh = b[3] - b[1]
            if ln.get("orientation") == "vertical" and abs(cx - mid_x) < 12.0 and lh > 80.0:
                has_mid_col_line = True
                break

    col_cfg: dict[str, Any] = {"count": col_cnt, "gap": col_gap}
    if has_mid_col_line:
        col_cfg["colLine"] = {"type": "SOLID", "width": "0.12 mm", "color": "#000000"}

    blocks: list[dict[str, Any]] = []

    for li, ln in enumerate(lines):
        b = ln.get("bbox_mm")
        if not b:
            continue
        cx = (b[0] + b[2]) / 2.0
        if has_mid_col_line and ln.get("orientation") == "vertical" and abs(cx - mid_x) < 12.0 and (b[3] - b[1]) > 80.0:
            continue
        blocks.append(
            {
                "slot_id": f"LINE_{li}",
                "type": "shape",
                "shapeType": "line",
                "placement": "fixed",
                "bbox": _bbox_from_mm(b, ln.get("page", 1)),
                "line": {"width": round(float(ln.get("width_mm", 0.12)), 2), "color": ln.get("color", "#000000")},
            }
        )

    for bi, dc in enumerate(geom.get("decorative_tables") or []):
        b = dc.get("bbox_mm")
        if not b:
            continue
        blocks.append(
            {
                "slot_id": f"BOX_{bi}",
                "type": "textbox",
                "placement": "fixed",
                "bbox": _bbox_from_mm(b, dc.get("page", 1)),
                "border": {"width": 0.12, "color": "#000000"},
                "blocks": [
                    {
                        "type": "paragraph",
                        "paraStyle": "p0",
                        "runs": [{"text": f"[FILL BOX_{bi}]", "charStyle": "c0"}],
                    }
                ],
            }
        )

    for ti, tb in enumerate(geom.get("tables") or []):
        b = tb.get("bbox_mm")
        if not b:
            continue
        cw = [round(float(x), 1) for x in (tb.get("col_widths_mm") or [40.0])]
        n_rows = max(1, int(tb.get("row_count", 1)))
        n_cols = len(cw)
        row_h = round(max(4.0, (b[3] - b[1]) / n_rows), 1)
        rows = [
            {
                "height": row_h,
                "cells": [
                    {
                        "rowSpan": 1,
                        "colSpan": 1,
                        "blocks": [
                            {
                                "type": "paragraph",
                                "paraStyle": "p0",
                                "runs": [{"text": f"[FILL TBL_{ti}_r{r}c{c}]", "charStyle": "c0"}],
                            }
                        ],
                    }
                    for c in range(n_cols)
                ],
            }
            for r in range(n_rows)
        ]
        blocks.append(
            {
                "slot_id": f"TBL_{ti}",
                "type": "table",
                "placement": "flow" if n_rows >= 6 else "fixed",
                "bbox": _bbox_from_mm(b, tb.get("page", 1)),
                "borderStyle": "solid",
                "colWidths": cw,
                "rows": rows,
            }
        )

    for fi, fg in enumerate(f for f in (geom.get("figures") or []) if not f.get("inside_table_id")):
        b = fg.get("bbox_mm")
        if not b:
            continue
        blocks.append(
            {
                "slot_id": f"FIG_{fi}",
                "type": "image",
                "src": fg.get("filename", ""),
                "placement": "fixed",
                "bbox": _bbox_from_mm(b, fg.get("page", 1)),
            }
        )

    blocks.sort(key=lambda blk: (blk["bbox"]["page"], blk["bbox"]["y"], blk["bbox"]["x"]))

    # 상단 전체 폭을 덮는 fixed 헤더 선/상자가 있으면 본문 흐름이 뒤로 파고들지 않도록 margin.top 보정
    top_margin = 15.0
    for blk in blocks:
        bb = blk["bbox"]
        if bb["page"] == 1 and bb["y"] < 42.0 and bb["w"] > w_mm * 0.6 and blk["type"] in ("shape", "textbox"):
            top_margin = max(top_margin, min(45.0, round(bb["y"] + bb["h"] + 2.0, 1)))

    return {
        "version": "0.1",
        "page": {
            "width": w_mm,
            "height": h_mm,
            "margin": {"top": top_margin, "bottom": 15.0, "left": 15.0, "right": 15.0, "header": 10.0, "footer": 10.0},
        },
        "sections": [{"columns": col_cfg, "blocks": blocks}],
    }


def format_grid_frame_prompt(skeleton: dict[str, Any]) -> str:
    """그리드 이미지 + 골격 슬롯 채우기 지침 생성."""
    skel_str = json.dumps(skeleton, ensure_ascii=False, indent=2)
    return (
        "## [중요] 시각적 좌표 그리드 & JSON 골격 틀(Skeleton Frame) 지침\n"
        "1. 첨부된 이미지에는 **10/20mm 파란색 좌표 눈금선**과 실측 영역 라벨(`BOX_i`, `TBL_i`, `LINE_i`, `FIG_i`)이 표시되어 있습니다.\n"
        "2. 아래 JSON 골격 틀의 `page`, `columns`, `LINE_*`, `BOX_*`, `TBL_*`, `FIG_*` 블록의 `type`, `placement`, `bbox` 좌표를 **그대로 유지**하세요.\n"
        "   - `[FILL BOX_i]`, `[FILL TBL_i_rXcY]` 자리에는 이미지와 OCR에서 해당 위치에 있는 실제 텍스트·수식·표 병합(`rowSpan`/`colSpan`)을 채워 넣으세요.\n"
        "   - 틀에 없는 일반 본문 문단·수식은 `paragraph` / `equation` 블록으로 알맞은 위치(`bbox.page`, `pageBreakBefore` 포함)에 추가하세요.\n"
        "   - `BOX_*`가 실제로는 본문 영역 전체를 감싸는 외곽선이라면, 안의 문단·수식을 `BOX_*`의 `blocks` 안에 넣거나 `BOX_*`를 유지한 채 위치를 맞추세요.\n\n"
        f"```json\n{skel_str}\n```"
    )


def run_grid_numeric_calibration(
    doc_id: str,
    pdf_path: Path,
    out_hwpx: Path,
    cur_json_doc: dict[str, Any],
    work_dir: Path,
    hwp,
    page_sz: tuple[int, int],
    layout_shell: Any,
    figures: Any,
    pdf_equations: Any,
    max_iters: int = 2,
) -> dict[str, Any]:
    """[비용 $0] 그리드 기준 렌더-비교-수치보정 반복 루프 (Strict Hill-Climbing)."""
    from json_to_hwpx import apply_json_patch, build_hwpx_from_json_dict
    from self_feedback import compute_layout_feedback, is_better_layout, render_pred_hwpx_to_pdf

    for it in range(1, max_iters + 1):
        it_dir = work_dir / f"iter_{it}"
        try:
            pred_pdf, _ = render_pred_hwpx_to_pdf(hwp, out_hwpx, it_dir / "cur")
            fb = compute_layout_feedback(pdf_path, pred_pdf)
        except Exception:
            break

        in_p = int(fb["input_pages"])
        pr_p = int(fb["pred_pages"])
        abs_dy = fb.get("mean_abs_dy_mm")
        signed_dy = fb.get("mean_dy_mm")
        dy_top = fb.get("dy_top_mm")

        if pr_p == in_p and abs_dy is not None and abs_dy < 2.5:
            break

        patch: dict[str, Any] = {}
        para_styles = (cur_json_doc.get("styles") or {}).get("para") or []

        if pr_p > in_p:
            patch["margin_delta"] = {"top": -2.0, "bottom": -2.0}
            para_updates = {}
            for ps in para_styles:
                pid = str(ps.get("id", ""))
                if pid:
                    cur_ls = int(ps.get("lineSpacing", 160) or 160)
                    para_updates[pid] = {"lineSpacing": max(115, round(cur_ls * 0.92))}
            if para_updates:
                patch["para_updates"] = para_updates
            patch["table_row_height_scale"] = {"0": 0.92, "1": 0.92, "2": 0.92}
        elif signed_dy is not None and abs(signed_dy) >= 2.5:
            # dy_top이 크면 margin.top으로 우선 이동, 나머지 잔여 오차는 lineSpacing으로 보정
            m_delta = 0.0
            if dy_top is not None and abs(dy_top) >= 2.0:
                m_delta = max(-5.0, min(5.0, round(-0.6 * dy_top, 1)))
                patch["margin_delta"] = {"top": m_delta}
            rem_dy = signed_dy - (-m_delta)
            if abs(rem_dy) >= 2.5 and para_styles:
                ls_scale = 0.94 if rem_dy > 0 else 1.06
                para_updates = {}
                for ps in para_styles:
                    pid = str(ps.get("id", ""))
                    if pid:
                        cur_ls = int(ps.get("lineSpacing", 160) or 160)
                        para_updates[pid] = {"lineSpacing": max(115, min(220, round(cur_ls * ls_scale)))}
                if para_updates:
                    patch["para_updates"] = para_updates

        if not patch:
            break

        try:
            cand_doc = apply_json_patch(cur_json_doc, patch)
            cand_hwpx = it_dir / f"{doc_id}_cal{it}.hwpx"
            _, next_doc = build_hwpx_from_json_dict(
                cand_doc,
                cand_hwpx,
                page_size_hwpunit=page_sz,
                layout_shell=layout_shell,
                figures=figures,
                pdf_equations=pdf_equations,
            )
            cand_pdf, _ = render_pred_hwpx_to_pdf(hwp, cand_hwpx, it_dir / "verify")
            fb_after = compute_layout_feedback(pdf_path, cand_pdf)
            improved, reason = is_better_layout(fb, fb_after)
            if improved:
                out_hwpx.write_bytes(cand_hwpx.read_bytes())
                cur_json_doc = next_doc
                print(
                    f"    [Grid 수치보정 #{it}] 적용 ({reason}): "
                    f"쪽={fb_after['pred_pages']}/{in_p}, "
                    f"SSIM={fb.get('page_ssim')}→{fb_after.get('page_ssim')}, "
                    f"|dy|={abs_dy}→{fb_after.get('mean_abs_dy_mm')}mm"
                )
            else:
                print(f"    [Grid 수치보정 #{it}] 중단 ({reason})")
                break
        except Exception:
            break

    return cur_json_doc
