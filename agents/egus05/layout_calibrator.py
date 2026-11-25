"""[레이아웃 캘리브레이터] 입력 PDF vs 예측 PDF 물리 좌표 역산기 (LLM 추가 호출 0회, 정답 미사용)

원리:
  1. 입력 PDF에서 각 줄(line)의 정확한 (page, x0, y0, x1, y1) (mm) 추출
  2. 중간 JSON의 각 블록(문단/표)을 입력 PDF 줄과 텍스트 매칭하여 목표 시작 위치(target_y0) 및 단(col) 판별
  3. 1차 HWPX를 한글로 PDF 변환해 각 블록의 실제 렌더링 위치(pred_y0) 측정
  4. (target_y0 - pred_y0) 차이만큼 문단의 spaceBefore(mm)를 결정론적으로 보정 (음수면 0, 양수면 누적 보정)
     → 문단/수식/표가 원본과 ±1~2mm 이내 위치에 놓이도록 하여 M1, M2, M5, M7 동시 개선
"""
from __future__ import annotations

import copy
import difflib
import re
from pathlib import Path
from typing import Any

try:
    import pymupdf as fitz
except ImportError:
    import fitz

PT_TO_MM = 25.4 / 72.0


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").strip()


def _block_text(blk: dict[str, Any]) -> str:
    btype = blk.get("type", "paragraph")
    if btype == "paragraph":
        return "".join(r.get("text", "") for r in (blk.get("runs") or []) if "text" in r)
    if btype == "table":
        parts = []
        for row in blk.get("rows") or []:
            for cell in row.get("cells") or []:
                for cb in cell.get("blocks") or []:
                    parts.append(_block_text(cb))
        return " ".join(parts)
    if btype == "textbox":
        return " ".join(_block_text(cb) for cb in (blk.get("blocks") or []))
    return ""


def _extract_lines_with_page(pdf_path: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    with fitz.open(pdf_path) as doc:
        for pg_idx, page in enumerate(doc, start=1):
            w_mm = page.rect.width * PT_TO_MM
            raw = page.get_text("dict")
            for blk in raw.get("blocks", []):
                if blk.get("type") != 0:
                    continue
                for ln in blk.get("lines", []):
                    txt = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
                    nrm = _norm(txt)
                    if not nrm:
                        continue
                    x0, y0, x1, y1 = ln["bbox"]
                    out.append(
                        {
                            "page": pg_idx,
                            "page_w_mm": w_mm,
                            "text": txt,
                            "norm": nrm,
                            "x0": x0 * PT_TO_MM,
                            "y0": y0 * PT_TO_MM,
                            "x1": x1 * PT_TO_MM,
                            "y1": y1 * PT_TO_MM,
                        }
                    )
    return out


def _match_block_y(blk_norm: str, lines: list[dict[str, Any]], min_sim: float = 0.55) -> dict[str, Any] | None:
    if len(blk_norm) < 3:
        return None
    prefix = blk_norm[: min(24, len(blk_norm))]
    best_line, best_score = None, 0.0
    for ln in lines:
        # 줄이 블록 앞부분을 포함하거나 높은 유사도를 가질 때
        if prefix in ln["norm"] or ln["norm"] in blk_norm:
            score = 0.95
        else:
            score = difflib.SequenceMatcher(None, prefix, ln["norm"][: len(prefix) + 6]).ratio()
        if score > best_score:
            best_score, best_line = score, ln
    return best_line if (best_line is not None and best_score >= min_sim) else None


def calibrate_margin_from_input(doc: dict[str, Any], input_pdf: Path) -> dict[str, Any]:
    """입력 PDF 1페이지의 실제 상단/좌우 여백으로 page.margin 보정."""
    calibrated = copy.deepcopy(doc)
    lines = [l for l in _extract_lines_with_page(input_pdf) if l["page"] == 1]
    if not lines:
        return calibrated

    pg = calibrated.setdefault("page", {})
    w_mm = float(pg.get("width", lines[0]["page_w_mm"]))
    mg = pg.setdefault("margin", {})

    min_x = min(l["x0"] for l in lines)
    min_y = min(l["y0"] for l in lines)
    max_x = max(l["x1"] for l in lines)

    mg["left"] = round(max(5.0, min(40.0, min_x)), 1)
    mg["top"] = round(max(5.0, min(40.0, min_y)), 1)
    mg["right"] = round(max(5.0, min(40.0, w_mm - max_x)), 1)
    return calibrated


def calibrate_json_layout(
    doc: dict[str, Any],
    input_pdf: Path,
    pred_pdf: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """입력 PDF vs 예측 PDF의 블록별 y좌표 차이를 역산해 paraStyle의 spaceBefore(mm) 보정.
    단, 각 블록마다 고유한 보정된 paraStyle을 복제해 M4-b 스타일 공유를 깨뜨리지 않도록
    비슷한 보정량(1.5mm 단위 버킷)끼리 묶어 재사용한다.
    """
    in_lines = _extract_lines_with_page(input_pdf)
    pr_lines = _extract_lines_with_page(pred_pdf)
    if not in_lines or not pr_lines:
        return doc, {"calibrated_blocks": 0}

    cal = copy.deepcopy(doc)
    styles = cal.setdefault("styles", {})
    para_list = styles.setdefault("para", [])
    para_by_id = {str(p.get("id")): p for p in para_list}

    sections = cal.get("sections") or []
    if not sections:
        return cal, {"calibrated_blocks": 0}

    # 블록 순서대로 (입력 y0, 예측 y0) 비교하며 누적 밀림 보정
    blocks = sections[0].get("blocks") or []
    cumulative_shift_mm = 0.0
    adjusted_cnt = 0
    bucket_cache: dict[tuple[str, float], str] = {}

    for blk in blocks:
        if blk.get("placement") == "fixed":
            continue
        b_txt = _norm(_block_text(blk))
        in_m = _match_block_y(b_txt, in_lines)
        pr_m = _match_block_y(b_txt, pr_lines)
        if in_m is None or pr_m is None or in_m["page"] != pr_m["page"]:
            continue

        # 같은 2단 내 좌/우 단 여부 체크 (쪽의 절반 기준)
        mid_x = in_m["page_w_mm"] / 2.0
        if (in_m["x0"] < mid_x) != (pr_m["x0"] < mid_x):
            continue

        # 현재 예측 위치에서 이미 앞 블록들에 의해 적용된 누적 shift를 감안한 순수 오차
        expected_pr_y = pr_m["y0"] + cumulative_shift_mm
        delta_mm = in_m["y0"] - expected_pr_y

        # 양수 오차(예측이 위에 있음 → 아래로 내려야 함)일 때 1.5mm 단위로 spaceBefore 추가
        if delta_mm > 1.5:
            add_mm = round(min(25.0, delta_mm) / 1.5) * 1.5
            base_pid = str(blk.get("paraStyle", "0"))
            b_key = (base_pid, add_mm)
            if b_key not in bucket_cache:
                base_p = copy.deepcopy(para_by_id.get(base_pid) or {
                    "id": base_pid, "align": "left", "lineSpacing": 150,
                    "indentLeft": 0, "indentFirst": 0, "spaceBefore": 0, "spaceAfter": 0,
                })
                new_pid = f"{base_pid}_sb{int(round(add_mm * 10))}"
                base_p["id"] = new_pid
                base_p["spaceBefore"] = round(float(base_p.get("spaceBefore", 0)) + add_mm, 1)
                para_list.append(base_p)
                para_by_id[new_pid] = base_p
                bucket_cache[b_key] = new_pid
            blk["paraStyle"] = bucket_cache[b_key]
            cumulative_shift_mm += add_mm
            adjusted_cnt += 1

    return cal, {"calibrated_blocks": adjusted_cnt, "total_shift_mm": round(cumulative_shift_mm, 1)}
