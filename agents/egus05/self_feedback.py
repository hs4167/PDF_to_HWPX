"""[2번 고도화] ReAct 시각·좌표 Self-Feedback 모듈 (Plan.md 4단계: 정답 미사용)

입력 PDF와 에이전트가 생성한 예측 HWPX(→ 한글 PDF 렌더링)만을 비교하여
정량적 레이아웃 오차(쪽 수, 여백, 세로 점유율, 주요 앵커 줄의 y좌표 밀림 mm/HWPUNIT, 누락 텍스트)를
산출하고, 두 페이지 이미지와 함께 LLM에 피드백해 수정하도록 유도합니다.
"""
from __future__ import annotations

import difflib
import re
import sys
from pathlib import Path
from typing import Any

try:
    import pymupdf as fitz
except ImportError:
    import fitz

REPO_ROOT = Path(__file__).resolve().parents[2]
EVAL_DIR = REPO_ROOT / "eval"
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

PT_TO_MM = 25.4 / 72.0
MM_TO_HWPUNIT = 283.4645669


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").strip()


def _extract_page_lines(pdf_path: Path, png_dir: Path | None = None, dpi: int = 150) -> dict[str, Any]:
    pages_out: list[dict[str, Any]] = []
    png_paths: list[Path] = []
    with fitz.open(pdf_path) as doc:
        for idx, page in enumerate(doc, start=1):
            if png_dir is not None:
                png_dir.mkdir(parents=True, exist_ok=True)
                p_img = png_dir / f"pred_page_{idx}.png"
                page.get_pixmap(dpi=dpi).save(p_img)
                png_paths.append(p_img)

            w_mm = round(page.rect.width * PT_TO_MM, 2)
            h_mm = round(page.rect.height * PT_TO_MM, 2)
            raw = page.get_text("dict")
            lines_info: list[dict[str, Any]] = []
            for blk in raw.get("blocks", []):
                if blk.get("type") != 0:
                    continue
                for ln in blk.get("lines", []):
                    txt = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
                    if not txt:
                        continue
                    x0, y0, x1, y1 = ln["bbox"]
                    lines_info.append(
                        {
                            "text": txt,
                            "norm": _norm(txt),
                            "x0": round(x0 * PT_TO_MM, 2),
                            "y0": round(y0 * PT_TO_MM, 2),
                            "x1": round(x1 * PT_TO_MM, 2),
                            "y1": round(y1 * PT_TO_MM, 2),
                        }
                    )
            lines_info.sort(key=lambda d: (d["y0"], d["x0"]))
            if lines_info:
                bbox = {
                    "min_x": min(l["x0"] for l in lines_info),
                    "min_y": min(l["y0"] for l in lines_info),
                    "max_x": max(l["x1"] for l in lines_info),
                    "max_y": max(l["y1"] for l in lines_info),
                }
            else:
                bbox = {"min_x": 0.0, "min_y": 0.0, "max_x": 0.0, "max_y": 0.0}
            pages_out.append({"page": idx, "w_mm": w_mm, "h_mm": h_mm, "bbox": bbox, "lines": lines_info})

    return {"page_count": len(pages_out), "pages": pages_out, "png_paths": png_paths}


def render_pred_hwpx_to_pdf(hwp, pred_hwpx: Path, work_dir: Path) -> tuple[Path, list[Path]]:
    """한글 COM으로 예측 HWPX를 PDF로 내보내고 150 DPI PNG 생성."""
    work_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = work_dir / "pred.pdf"
    hwp.to_pdf(pred_hwpx.resolve(), pdf_path.resolve())
    info = _extract_page_lines(pdf_path, png_dir=work_dir / "pngs", dpi=150)
    return pdf_path, info["png_paths"]


def compute_visual_ssim(input_pdf: Path, pred_pdf: Path, dpi: int = 120) -> float | None:
    """입력 PDF와 예측 PDF의 페이지별 흑백 이미지 SSIM 평균 (정답 미사용 대리 신호)."""
    import numpy as np
    from PIL import Image

    try:
        from objsim import ssim as eval_ssim
    except Exception:
        return None

    scores: list[float] = []
    with fitz.open(input_pdf) as d_in, fitz.open(pred_pdf) as d_pr:
        n = min(len(d_in), len(d_pr))
        if n == 0:
            return None
        for i in range(n):
            pix_a = d_in[i].get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
            pix_b = d_pr[i].get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
            a = np.frombuffer(pix_a.samples, dtype=np.uint8).reshape(pix_a.height, pix_a.width).astype(float)
            b = np.frombuffer(pix_b.samples, dtype=np.uint8).reshape(pix_b.height, pix_b.width).astype(float)
            if a.shape != b.shape:
                b = np.asarray(Image.fromarray(b.astype(np.uint8)).resize((a.shape[1], a.shape[0])), dtype=float)
            scores.append(float(eval_ssim(a, b)))
    return round(sum(scores) / len(scores), 4) if scores else None


def is_better_layout(before_fb: dict[str, Any], after_fb: dict[str, Any]) -> tuple[bool, str]:
    """[Phase 4] Strict Hill-Climbing 채택 기준 (쪽 수 + 픽셀 SSIM + 평균 |dy|, 정답 미사용)."""
    in_p = int(before_fb["input_pages"])
    b_err = abs(int(before_fb["pred_pages"]) - in_p)
    a_err = abs(int(after_fb["pred_pages"]) - in_p)

    # 1) 쪽 수 오차가 커지면 무조건 거부, 줄어들면 채택
    if a_err > b_err:
        return False, f"page_error_worsened({before_fb['pred_pages']}->{after_fb['pred_pages']}/{in_p})"
    if a_err < b_err:
        return True, f"page_count_fixed({before_fb['pred_pages']}->{after_fb['pred_pages']}/{in_p})"

    b_ssim = before_fb.get("page_ssim")
    a_ssim = after_fb.get("page_ssim")
    b_dy = before_fb.get("mean_abs_dy_mm")
    a_dy = after_fb.get("mean_abs_dy_mm")

    # 2) 시각적 SSIM이 유의미하게 개선(+0.005 이상)되면 채택
    if b_ssim is not None and a_ssim is not None and a_ssim >= b_ssim + 0.005:
        return True, f"ssim_improved({b_ssim:.4f}->{a_ssim:.4f})"

    # 3) 평균 |dy|가 개선되고 SSIM이 크게 악화(-0.015 초과)되지 않았으면 채택
    if b_dy is not None and a_dy is not None and a_dy < b_dy - 0.3:
        if b_ssim is None or a_ssim is None or a_ssim >= b_ssim - 0.015:
            return True, f"dy_improved({b_dy:.2f}->{a_dy:.2f}mm)"

    return False, f"no_improvement(ssim={b_ssim}->{a_ssim}, dy={b_dy}->{a_dy})"


def compute_layout_feedback(input_pdf: Path, pred_pdf: Path) -> dict[str, Any]:
    """입력 PDF vs 예측 PDF의 정량적 레이아웃 오차 분석 (쪽 수 + SSIM + 단별 점유율 + 앵커 |dy|, 정답 미사용)."""
    in_info = _extract_page_lines(input_pdf)
    pr_info = _extract_page_lines(pred_pdf)
    page_ssim = compute_visual_ssim(input_pdf, pred_pdf)

    report_lines: list[str] = []
    report_lines.append("### 1. 쪽 수 · 용지 규격 · 페이지 시각 유사도(SSIM)")
    ssim_str = f"{page_ssim:.4f}" if page_ssim is not None else "N/A"
    report_lines.append(
        f"- 입력 PDF: {in_info['page_count']}쪽 | 예측 PDF: {pr_info['page_count']}쪽 | 페이지 이미지 SSIM: `{ssim_str}`"
    )
    if pr_info["page_count"] > in_info["page_count"]:
        report_lines.append(
            f"  ⚠️ **쪽 넘침 발생**: 예측 문서가 {pr_info['page_count'] - in_info['page_count']}쪽 더 많습니다. "
            "여백·줄간격·표 행 높이를 줄여 반드시 입력과 같은 쪽 수 안에 들어오게 수정하세요."
        )
    elif pr_info["page_count"] < in_info["page_count"]:
        report_lines.append("  ⚠️ **쪽 부족 발생**: 내용이 누락되었거나 지나치게 압축되었습니다.")

    report_lines.append("\n### 2. 쪽별 콘텐츠 영역(bbox_mm) 및 세로 점유율 비교")
    for p_idx in range(min(in_info["page_count"], pr_info["page_count"])):
        ip = in_info["pages"][p_idx]
        pp = pr_info["pages"][p_idx]
        ib, pb = ip["bbox"], pp["bbox"]
        in_h = max(1.0, ib["max_y"] - ib["min_y"])
        pr_h = max(1.0, pb["max_y"] - pb["min_y"])
        ratio = pr_h / in_h
        dy_top = pb["min_y"] - ib["min_y"]
        dy_bot = pb["max_y"] - ib["max_y"]
        dx_left = pb["min_x"] - ib["min_x"]

        report_lines.append(
            f"- **Page {p_idx + 1}**:\n"
            f"  - 입력 영역: x=[{ib['min_x']:.1f}, {ib['max_x']:.1f}]mm, y=[{ib['min_y']:.1f}, {ib['max_y']:.1f}]mm (높이 {in_h:.1f}mm)\n"
            f"  - 예측 영역: x=[{pb['min_x']:.1f}, {pb['max_x']:.1f}]mm, y=[{pb['min_y']:.1f}, {pb['max_y']:.1f}]mm (높이 {pr_h:.1f}mm)\n"
            f"  - 오차: 상단 여백 차이 `{dy_top:+.1f}mm` ({round(dy_top * MM_TO_HWPUNIT):+d} HWPUNIT), "
            f"좌측 여백 차이 `{dx_left:+.1f}mm` ({round(dx_left * MM_TO_HWPUNIT):+d} HWPUNIT), "
            f"하단 끝 차이 `{dy_bot:+.1f}mm`, 세로 길이 비율 `{ratio:.2f}x`"
        )
        if ratio < 0.88:
            report_lines.append(
                f"  ⚠️ **수직 압축됨 ({ratio:.2f}x)**: 본문 줄간격(`paraPrIDRef` 145→160%)과 표 행 높이(`cellSz height`), "
                f"문단 사이 간격을 약 {round((1 / ratio - 1) * 100)}% 늘려 하단이 y={ib['max_y']:.1f}mm 근처까지 내려오게 하세요."
            )
        elif ratio > 1.12:
            report_lines.append(
                f"  ⚠️ **수직 팽창됨 ({ratio:.2f}x)**: 줄간격·표 행 높이를 약 {round((1 - 1 / ratio) * 100)}% 줄여 하단이 y={ib['max_y']:.1f}mm 근처에 맞게 하세요."
            )

    # 3) 앵커 텍스트 줄별 y좌표 밀림 측정
    report_lines.append("\n### 3. 주요 앵커 문장별 세로(y) 위치 오차 (예측 − 입력)")
    all_drifts: list[float] = []
    signed_drifts: list[float] = []
    first_dy_top: float | None = None
    if in_info["pages"] and pr_info["pages"]:
        ib0 = in_info["pages"][0].get("bbox")
        pb0 = pr_info["pages"][0].get("bbox")
        if ib0 and pb0:
            first_dy_top = round(pb0["min_y"] - ib0["min_y"], 2)
    for p_idx in range(min(in_info["page_count"], pr_info["page_count"])):
        in_lines = [l for l in in_info["pages"][p_idx]["lines"] if len(l["norm"]) >= 5]
        pr_lines = [l for l in pr_info["pages"][p_idx]["lines"] if len(l["norm"]) >= 5]
        if not in_lines or not pr_lines:
            continue
        # 고르게 최대 12개 앵커 샘플링
        step = max(1, len(in_lines) // 12)
        sampled = in_lines[::step][:12]
        matched_rows: list[str] = []
        missing_rows: list[str] = []
        for il in sampled:
            best_l, best_r = None, 0.0
            for pl in pr_lines:
                r = difflib.SequenceMatcher(None, il["norm"], pl["norm"]).ratio()
                if r > best_r:
                    best_r, best_l = r, pl
            if best_l is not None and best_r >= 0.7:
                dy = best_l["y0"] - il["y0"]
                dx = best_l["x0"] - il["x0"]
                all_drifts.append(abs(dy))
                signed_drifts.append(dy)
                direction = "위로 올라감(간격 늘려야 함)" if dy < -2.0 else ("아래로 밀림(간격 줄여야 함)" if dy > 2.0 else "양호")
                matched_rows.append(
                    f"  - p.{p_idx + 1} `\"{il['text'][:24]}\"`: 입력 y={il['y0']:.1f}mm → 예측 y={best_l['y0']:.1f}mm "
                    f"(dy=`{dy:+.1f}mm` / `{round(dy * MM_TO_HWPUNIT):+d}` HWPUNIT, dx=`{dx:+.1f}mm`) → {direction}"
                )
            else:
                missing_rows.append(f"  - p.{p_idx + 1} 누락 의심: `\"{il['text'][:35]}\"` (입력 y={il['y0']:.1f}mm)")
        report_lines.extend(matched_rows)
        if missing_rows:
            report_lines.append("  [누락 의심 줄]")
            report_lines.extend(missing_rows[:5])

    mean_abs_dy = round(sum(all_drifts) / len(all_drifts), 2) if all_drifts else None
    mean_dy = round(sum(signed_drifts) / len(signed_drifts), 2) if signed_drifts else None
    return {
        "input_pages": in_info["page_count"],
        "pred_pages": pr_info["page_count"],
        "page_ssim": page_ssim,
        "mean_abs_dy_mm": mean_abs_dy,
        "mean_dy_mm": mean_dy,
        "dy_top_mm": first_dy_top,
        "report": "\n".join(report_lines),
    }


def build_visual_react_prompt(
    feedback_report: str,
    prev_section_xml: str,
    round_idx: int,
    n_input_pages: int,
    n_pred_pages: int,
) -> str:
    """ReAct Observation(시각 이미지 + 정량 오차) → Thought → Action 수정 프롬프트 생성."""
    return (
        f"## ReAct 시각·좌표 자기 피드백 (Round {round_idx})\n"
        f"첨부된 이미지 중 **앞의 {n_input_pages}장은 원본 입력 PDF**, **뒤의 {n_pred_pages}장은 직전에 당신이 생성한 HWPX를 한글로 렌더링한 결과**입니다.\n\n"
        "아래 정량 비교 결과를 **Observation**으로 삼아, `<reasoning>`에서 **Thought(원인 진단 + 구체적 HWPUNIT 수치 조정 계획)**를 세운 뒤, "
        "**Action**으로 수정된 완전한 `<section0_xml>...</section0_xml>`을 출력하세요.\n\n"
        f"### Observation (입력 PDF vs 예측 PDF 정량 비교)\n{feedback_report}\n\n"
        "### 핵심 수정 전략\n"
        "1. **상단·좌우 여백(`hp:margin`) 보정**: 위 `상단 여백 차이` / `좌측 여백 차이` HWPUNIT만큼 `top`/`left`/`right` 여백을 정확히 가감하세요.\n"
        "2. **세로 밀림(dy) 제거 (M1·M5·M7 직결)**: 각 앵커 문장의 `dy`가 음수(위로 올라감)면 해당 구간의 `paraPrIDRef`(145%→160%), 빈 문단 간격, 또는 표의 `<hp:cellSz height=\"...\"/>` 값을 `|dy|` HWPUNIT에 비례해 키우세요. 반대로 양수(아래로 밀림)나 쪽 넘침이면 줄이세요.\n"
        "3. **단 폭·표 열 너비(`cellSz width`) 보정**: 두 이미지를 눈으로 비교해 열 너비나 2단 간격(`sameGap`)이 다르면 정확히 맞추세요.\n"
        "4. **누락 텍스트·수식·표 셀 복원**: 누락 의심 줄이 있으면 빠짐없이 복원하고, 기존에 잘 맞은 구조와 유효한 OWPML 문법은 유지하세요.\n\n"
        f"### 직전 `section0.xml` (이 XML을 기반으로 수치와 구조를 정밀 수정하세요)\n```xml\n{prev_section_xml}\n```"
    )
