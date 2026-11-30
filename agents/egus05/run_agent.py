"""PDF → HWPX 에이전트 일괄 실행기 (2번 CoT 프롬프트 + 3번 Upstage OCR 통합)

규칙 준수 (agents/README.md):
  - 입력: data/inputs/{문서}.pdf 만 읽음 (정답 HWPX, data/gt/, 평가 점수 미사용)
  - 출력: results/{실험 이름}/pred/{문서}.hwpx
  - 공용 코드(eval/, tools/)는 import만 하고 수정하지 않음

사용 예:
  # dev 10개 문서 중 exam_1, report_0만 Upstage OCR + CoT + XML 규칙으로 생성
  python run_agent.py --exp egus05_cot_ocr_1122 --provider anthropic --model claude-sonnet-4-20250514 --prompt cot_ocr_rules --only exam_1 report_0

  # Ablation 1: 단순 프롬프트 (OCR 없음)
  python run_agent.py --exp egus05_direct_1122 --provider openai --model gpt-4o --prompt direct --no-upstage --split dev

  # Ablation 2: CoT + PyMuPDF만 (Upstage 제외)
  python run_agent.py --exp egus05_cot_pymupdf_1122 --provider gemini --model gemini-2.5-pro --prompt cot_ocr_rules --no-upstage --split dev

  # 생성 후 평가 (eval/ 폴더에서)
  cd ../../eval
  python run_eval.py --exp egus05_cot_ocr_1122 --pred ../results/egus05_cot_ocr_1122/pred --split dev
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent
REPO_ROOT = AGENT_DIR.parents[1]
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from hwpx_packager import build_hwpx_from_llm_output, extract_xml_blocks  # noqa: E402
from json_to_hwpx import (  # noqa: E402
    apply_json_patch,
    build_hwpx_from_json,
    build_hwpx_from_json_dict,
    extract_json_any,
)
from llm_client import LLMClient  # noqa: E402
from ocr_upstage import extract_layout_shell, format_ocr_context_for_llm, run_ocr_pipeline  # noqa: E402
from prompts import build_prompts, build_refine_prompt  # noqa: E402
from prompts_json import (  # noqa: E402
    build_json_patch_react_prompt,
    build_json_prompts,
    build_json_react_prompt,
    build_pass1_skeleton_prompt,
    build_pass2_content_prompt,
)
from self_feedback import (  # noqa: E402
    build_visual_react_prompt,
    compute_layout_feedback,
    is_better_layout,
    render_pred_hwpx_to_pdf,
)
from grid_frame import (
    build_skeleton_frame,
    draw_grid_overlay_images,
    format_grid_frame_prompt,
    run_grid_numeric_calibration,
)


def run_single_doc(
    doc_id: str,
    pdf_path: Path,
    out_hwpx: Path,
    log_dir: Path,
    client: LLMClient,
    prompt_mode: str,
    cache_dir: Path,
    use_upstage: bool,
    ocr_backend: str,
    refresh_ocr: bool,
    retries: int,
    dry_run: bool,
    out_format: str = "xml",
    two_pass: bool = False,
    patch_react: bool = True,
    react_rounds: int = 0,
    react_dy_threshold: float = 3.0,
    grid_frame: bool = False,
    no_cot: bool = False,
    hwp=None,
) -> dict:
    t0 = time.time()
    log_dir.mkdir(parents=True, exist_ok=True)

    # 1) OCR / PyMuPDF 전처리 (direct/cot 모드라도 페이지 PNG 렌더링을 위해 PyMuPDF 실행)
    need_upstage = use_upstage and prompt_mode in {"direct_ocr", "cot_ocr", "cot_ocr_rules"}
    eff_backend = ocr_backend if prompt_mode in {"direct_ocr", "cot_ocr", "cot_ocr_rules"} else "none"
    ocr_data = run_ocr_pipeline(
        pdf_path=pdf_path,
        cache_dir=cache_dir,
        use_upstage=need_upstage,
        force_refresh=refresh_ocr,
        ocr_backend=eff_backend,
    )
    page_images = [Path(p) for p in ocr_data["pymupdf"]["page_images"]]
    llm_images = page_images
    ocr_context = format_ocr_context_for_llm(ocr_data) if prompt_mode in {"direct_ocr", "cot_ocr", "cot_ocr_rules"} else None

    # 2) 프롬프트 구성 (xml vs json, 선택적 2-Pass 역할 분리)
    style_summary = ocr_data["pymupdf"]["style_summary"]
    page_count = ocr_data["pymupdf"]["page_count"]
    pdf_equations = ocr_data.get("pdf_equations") or []
    layout_shell = None
    total_in, total_out = 0, 0
    pass1_skeleton = None

    if out_format == "json" and two_pass and not dry_run:
        p1_sys, p1_user = build_pass1_skeleton_prompt(ocr_data=ocr_data, ocr_context=ocr_context)
        (log_dir / f"{doc_id}_pass1_prompt.txt").write_text(
            f"=== SYSTEM ===\n{p1_sys}\n\n=== USER ===\n{p1_user}", encoding="utf-8"
        )
        try:
            p1_resp = client.generate(system_prompt=p1_sys, user_prompt=p1_user, image_paths=page_images)
            total_in += p1_resp.input_tokens or 0
            total_out += p1_resp.output_tokens or 0
            (log_dir / f"{doc_id}_pass1_raw.txt").write_text(p1_resp.text, encoding="utf-8")
            pass1_skeleton = extract_json_any(p1_resp.text)
            print(
                f"    [Pass 1] 골격 확정: cols={pass1_skeleton.get('columns')}, "
                f"regions={len(pass1_skeleton.get('regions') or [])}개"
            )
        except Exception as ex:
            print(f"    [Pass 1] 건너뜀 (단일 패스로 진행): {ex}")

    if out_format == "json":
        if pass1_skeleton is not None:
            sys_prompt, user_prompt = build_pass2_content_prompt(
                ocr_data=ocr_data, ocr_context=ocr_context, pass1_skeleton=pass1_skeleton
            )
        else:
            sys_prompt, user_prompt = build_json_prompts(ocr_data=ocr_data, ocr_context=ocr_context, no_cot=no_cot)
        if grid_frame:
            llm_images = draw_grid_overlay_images(page_images, ocr_data, log_dir / f"{doc_id}_grid")
            skeleton = build_skeleton_frame(ocr_data)
            user_prompt = user_prompt + "\n\n" + format_grid_frame_prompt(skeleton)
    else:
        sys_prompt, user_prompt = build_prompts(
            mode=prompt_mode,
            ocr_context=ocr_context,
            style_summary=style_summary,
            page_count=page_count,
        )
    (log_dir / f"{doc_id}_prompt.txt").write_text(
        f"=== SYSTEM ===\n{sys_prompt}\n\n=== USER ===\n{user_prompt}", encoding="utf-8"
    )

    if dry_run:
        return {
            "doc": doc_id,
            "status": "dry_run",
            "pages": len(page_images),
            "prompt_chars": len(sys_prompt) + len(user_prompt),
            "seconds": round(time.time() - t0, 2),
        }

    # 3) LLM 호출 + XML/JSON 검증 실패 시 Self-Refine 재시도
    last_err = ""
    last_text = ""
    built_ok = False
    cur_json_doc = None
    p0 = ocr_data["pymupdf"]["pages"][0]
    page_sz = (int(p0["width_hwpunit"]), int(p0["height_hwpunit"]))

    for attempt in range(retries + 1):
        cur_user_prompt = user_prompt if attempt == 0 else (
            user_prompt + "\n\n---\n\n" + build_refine_prompt(last_text, last_err)
        )
        resp = client.generate(system_prompt=sys_prompt, user_prompt=cur_user_prompt, image_paths=llm_images)
        last_text = resp.text
        total_in += resp.input_tokens or 0
        total_out += resp.output_tokens or 0
        (log_dir / f"{doc_id}_raw_try{attempt}.txt").write_text(last_text, encoding="utf-8")

        try:
            if out_format == "json":
                _, cur_json_doc = build_hwpx_from_json(
                    last_text,
                    out_hwpx,
                    page_size_hwpunit=page_sz,
                    layout_shell=layout_shell,
                    figures=ocr_data.get("figures"),
                    pdf_equations=pdf_equations,
                )
            else:
                build_hwpx_from_llm_output(
                    last_text,
                    out_hwpx,
                    figures=ocr_data.get("figures"),
                    page_size_hwpunit=page_sz,
                    style_summary=style_summary,
                )
            # 한글 COM이 연결되어 있으면 실제 열림(M0)까지 즉시 검증
            if hwp is not None:
                render_pred_hwpx_to_pdf(hwp, out_hwpx, log_dir / f"{doc_id}_init_verify")
            built_ok = True
            break
        except Exception as ex:
            last_err = str(ex)
            print(f"    [재시도 {attempt + 1}/{retries + 1}] 빌드/열림 실패: {last_err.splitlines()[0]}")

    if not built_ok:
        return {
            "doc": doc_id,
            "status": "failed",
            "attempts": retries + 1,
            "error": last_err,
            "input_tokens": total_in,
            "output_tokens": total_out,
            "seconds": round(time.time() - t0, 2),
        }

    # 4) ReAct 시각·좌표 Self-Feedback 루프 (정답 미사용: 입력 PDF vs 예측 PDF만 비교)
    react_history: list[dict] = []
    if react_rounds > 0 and hwp is not None:
        _, cur_sec_xml = extract_xml_blocks(last_text)
        for r_idx in range(1, react_rounds + 1):
            fb_dir = log_dir / f"{doc_id}_react_r{r_idx}"
            try:
                pred_pdf, pred_pngs = render_pred_hwpx_to_pdf(hwp, out_hwpx, fb_dir)
                fb = compute_layout_feedback(pdf_path, pred_pdf)
                (fb_dir / "feedback.txt").write_text(fb["report"], encoding="utf-8")

                # 비용 절감: 쪽 수가 일치하고 평균 |dy|가 임계값 미만이면 추가 LLM 호출 생략
                if (
                    fb["pred_pages"] == fb["input_pages"]
                    and fb["mean_abs_dy_mm"] is not None
                    and fb["mean_abs_dy_mm"] < react_dy_threshold
                ):
                    print(
                        f"    [ReAct R{r_idx}] 생략 (이미 양호: 쪽={fb['pred_pages']}/{fb['input_pages']}, "
                        f"평균 |dy|={fb['mean_abs_dy_mm']}mm < {react_dy_threshold}mm)"
                    )
                    react_history.append(
                        {
                            "round": r_idx,
                            "skipped": True,
                            "before_pages": fb["pred_pages"],
                            "before_dy_mm": fb["mean_abs_dy_mm"],
                        }
                    )
                    break

                print(
                    f"    [ReAct R{r_idx}] 쪽={fb['pred_pages']}/{fb['input_pages']}, "
                    f"SSIM={fb.get('page_ssim')}, 평균 |dy|={fb['mean_abs_dy_mm']}mm → 수정 생성 중..."
                )
                use_patch = (out_format == "json" and patch_react and cur_json_doc is not None)
                if use_patch:
                    r_sys, r_user = build_json_patch_react_prompt(
                        feedback_report=fb["report"],
                        prev_json_doc=cur_json_doc,
                        round_idx=r_idx,
                        n_input_pages=len(page_images),
                        n_pred_pages=len(pred_pngs),
                    )
                    r_resp = client.generate(
                        system_prompt=r_sys,
                        user_prompt=r_user,
                        image_paths=llm_images + pred_pngs,
                    )
                else:
                    if out_format == "json" and cur_json_doc is not None:
                        react_prompt = build_json_react_prompt(
                            feedback_report=fb["report"],
                            prev_json_doc=cur_json_doc,
                            round_idx=r_idx,
                            n_input_pages=len(page_images),
                            n_pred_pages=len(pred_pngs),
                        )
                    else:
                        react_prompt = build_visual_react_prompt(
                            feedback_report=fb["report"],
                            prev_section_xml=cur_sec_xml or "",
                            round_idx=r_idx,
                            n_input_pages=len(page_images),
                            n_pred_pages=len(pred_pngs),
                        )
                    r_resp = client.generate(
                        system_prompt=sys_prompt,
                        user_prompt=user_prompt + "\n\n---\n\n" + react_prompt,
                        image_paths=llm_images + pred_pngs,
                    )
                total_in += r_resp.input_tokens or 0
                total_out += r_resp.output_tokens or 0
                (fb_dir / "raw_refined.txt").write_text(r_resp.text, encoding="utf-8")

                # 임시 파일로 먼저 빌드·검증해 개선 시에만 덮어씀 (Strict Hill-Climbing)
                cand_hwpx = fb_dir / f"{doc_id}_r{r_idx}.hwpx"
                next_json_doc = cur_json_doc
                if use_patch:
                    patch_obj = extract_json_any(r_resp.text)
                    (fb_dir / "patch.json").write_text(
                        json.dumps(patch_obj, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                    patched_doc = apply_json_patch(cur_json_doc, patch_obj)
                    _, next_json_doc = build_hwpx_from_json_dict(
                        patched_doc,
                        cand_hwpx,
                        page_size_hwpunit=page_sz,
                        layout_shell=layout_shell,
                        figures=ocr_data.get("figures"),
                        pdf_equations=pdf_equations,
                    )
                elif out_format == "json":
                    _, next_json_doc = build_hwpx_from_json(
                        r_resp.text,
                        cand_hwpx,
                        page_size_hwpunit=page_sz,
                        layout_shell=layout_shell,
                        figures=ocr_data.get("figures"),
                        pdf_equations=pdf_equations,
                    )
                else:
                    build_hwpx_from_llm_output(
                        r_resp.text,
                        cand_hwpx,
                        figures=ocr_data.get("figures"),
                        page_size_hwpunit=page_sz,
                        style_summary=style_summary,
                    )
                # 한글에서 열리는지 + Strict Hill-Climbing (쪽 수 + SSIM + |dy|) 확인 후 반영
                cand_pdf, _ = render_pred_hwpx_to_pdf(hwp, cand_hwpx, fb_dir / "verify")
                fb_after = compute_layout_feedback(pdf_path, cand_pdf)
                (fb_dir / "feedback_after.txt").write_text(fb_after["report"], encoding="utf-8")

                improved, reason = is_better_layout(fb, fb_after)
                if not improved:
                    print(f"    [ReAct R{r_idx}] 반영 거부 ({reason})")
                    react_history.append(
                        {
                            "round": r_idx,
                            "mode": "patch" if use_patch else "full",
                            "before_pages": fb["pred_pages"],
                            "after_pages": fb_after["pred_pages"],
                            "before_ssim": fb.get("page_ssim"),
                            "after_ssim": fb_after.get("page_ssim"),
                            "before_dy_mm": fb["mean_abs_dy_mm"],
                            "after_dy_mm": fb_after["mean_abs_dy_mm"],
                            "applied": False,
                            "reason": reason,
                        }
                    )
                    continue

                out_hwpx.write_bytes(cand_hwpx.read_bytes())
                cur_json_doc = next_json_doc
                if out_format != "json":
                    _, cur_sec_xml = extract_xml_blocks(r_resp.text)
                print(
                    f"    [ReAct R{r_idx}] 적용 완료 ({reason}): "
                    f"쪽={fb_after['pred_pages']}/{fb_after['input_pages']}, "
                    f"SSIM={fb.get('page_ssim')}→{fb_after.get('page_ssim')}, "
                    f"|dy|={fb['mean_abs_dy_mm']}→{fb_after['mean_abs_dy_mm']}mm"
                )
                react_history.append(
                    {
                        "round": r_idx,
                        "mode": "patch" if use_patch else "full",
                        "before_pages": fb["pred_pages"],
                        "after_pages": fb_after["pred_pages"],
                        "before_ssim": fb.get("page_ssim"),
                        "after_ssim": fb_after.get("page_ssim"),
                        "before_dy_mm": fb["mean_abs_dy_mm"],
                        "after_dy_mm": fb_after["mean_abs_dy_mm"],
                        "applied": True,
                        "reason": reason,
                    }
                )
            except Exception as ex:
                print(f"    [ReAct R{r_idx}] 건너뜀 (기존 정상 HWPX 유지): {ex}")
                react_history.append({"round": r_idx, "applied": False, "error": str(ex)})

    if grid_frame and out_format == "json" and cur_json_doc is not None and hwp is not None:
        cur_json_doc = run_grid_numeric_calibration(
            doc_id=doc_id,
            pdf_path=pdf_path,
            out_hwpx=out_hwpx,
            cur_json_doc=cur_json_doc,
            work_dir=log_dir / f"{doc_id}_grid_cal",
            hwp=hwp,
            page_sz=page_sz,
            layout_shell=layout_shell,
            figures=ocr_data.get("figures"),
            pdf_equations=pdf_equations,
            max_iters=2,
        )

    return {
        "doc": doc_id,
        "status": "ok",
        "attempts": attempt + 1,
        "react": react_history,
        "input_tokens": total_in,
        "output_tokens": total_out,
        "seconds": round(time.time() - t0, 2),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="PDF to HWPX 에이전트 실행 (Upstage OCR + CoT 프롬프트)")
    ap.add_argument("--exp", required=True, help="실험 이름 (예: egus05_cot_ocr_1122)")
    ap.add_argument("--provider", default="anthropic", choices=["anthropic", "openai", "gemini"])
    ap.add_argument("--model", required=True, help="모델명 (예: claude-sonnet-4-20250514, gpt-4o, gemini-2.5-pro)")
    ap.add_argument(
        "--prompt",
        default="cot_ocr_rules",
        choices=["direct", "direct_ocr", "cot", "cot_ocr", "cot_ocr_rules"],
        help="프롬프트 전략 (Ablation 비교용)",
    )
    ap.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    ap.add_argument("--only", nargs="*", help="특정 문서 ID만 실행 (예: exam_1 report_0)")
    ap.add_argument("--no-upstage", action="store_true", help="Upstage API 비활성화 (PyMuPDF만 사용)")
    ap.add_argument(
        "--ocr-backend",
        default="auto",
        choices=["auto", "local", "upstage", "none"],
        help="OCR 백엔드 (auto=Upstage 시도 후 로컬 RapidOCR 폴백, local=무료 로컬 OCR)",
    )
    ap.add_argument("--refresh-ocr", action="store_true", help="OCR 캐시 무시하고 다시 호출")
    ap.add_argument(
        "--format",
        default="json",
        choices=["xml", "json"],
        help="출력 방식 (json=B안 중간 JSON→결정론적 매핑[권장], xml=A안 직접 XML)",
    )
    ap.add_argument("--two-pass", action="store_true", help="[Phase 3] Pass 1 골격 분류 → Pass 2 정밀 JSON 생성")
    ap.add_argument("--grid-frame", action="store_true", help="시각 좌표 그리드 오버레이 + 실측 JSON 골격 틀(Skeleton Frame) 제공")
    ap.add_argument("--no-cot", action="store_true", help="B안 JSON 생성 시 프롬프트 <reasoning> CoT 생략")
    ap.add_argument(
        "--no-patch-react",
        action="store_true",
        help="[Phase 4] JSON 패치형 ReAct 대신 전체 JSON 재작성형 ReAct 사용",
    )
    ap.add_argument("--retries", type=int, default=2, help="빌드 실패 시 Self-Refine 재시도 횟수")
    ap.add_argument("--react-rounds", type=int, default=0, help="시각·좌표 ReAct 자기 피드백 라운드 수 (0=끄기)")
    ap.add_argument("--react-dy-threshold", type=float, default=3.0, help="이 값(mm) 미만이면 ReAct 생략 (비용 절감)")
    ap.add_argument("--max-tokens", type=int, default=65536)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument(
        "--thinking-level",
        default="LOW",
        choices=["NONE", "MINIMAL", "LOW", "MEDIUM", "HIGH"],
        help="Gemini 사고 강도 (NONE이면 미지정, 기본 LOW)",
    )
    ap.add_argument("--dry-run", action="store_true", help="LLM 호출 없이 OCR + 프롬프트 생성만 점검")
    args = ap.parse_args()

    split_path = REPO_ROOT / "data" / "split.json"
    split = json.loads(split_path.read_text(encoding="utf-8"))
    docs = args.only or (list(split["docs"]) if args.split == "all" else split[args.split])

    inputs_dir = REPO_ROOT / "data" / "inputs"
    exp_dir = REPO_ROOT / "results" / args.exp
    pred_dir = exp_dir / "pred"
    log_dir = exp_dir / "agent_logs"
    cache_dir = AGENT_DIR / "cache" / "ocr"

    client = LLMClient(
        provider=args.provider,
        model=args.model,
        max_tokens=args.max_tokens,
        temperature=args.temperature,
        thinking_level=None if args.thinking_level == "NONE" else args.thinking_level,
    )

    hwp = None
    if (args.react_rounds > 0 or args.grid_frame) and not args.dry_run:
        eval_dir = REPO_ROOT / "eval"
        if str(eval_dir) not in sys.path:
            sys.path.insert(0, str(eval_dir))
        from render import Hangul  # noqa: E402

        hwp = Hangul("FilePathCheckerModule")

    records = []
    t_all = time.time()
    try:
        for i, doc_id in enumerate(docs, start=1):
            pdf_path = inputs_dir / f"{doc_id}.pdf"
            if not pdf_path.is_file():
                print(f"[{i}/{len(docs)}] {doc_id}: 입력 PDF 없음 ({pdf_path}) → 건너뜀")
                records.append({"doc": doc_id, "status": "missing_pdf"})
                continue

            print(
                f"[{i}/{len(docs)}] {doc_id}: 실행 중 "
                f"(prompt={args.prompt}, upstage={not args.no_upstage}, react={args.react_rounds})..."
            )
            try:
                rec = run_single_doc(
                    doc_id=doc_id,
                    pdf_path=pdf_path,
                    out_hwpx=pred_dir / f"{doc_id}.hwpx",
                    log_dir=log_dir,
                    client=client,
                    prompt_mode=args.prompt,
                    cache_dir=cache_dir,
                    use_upstage=not args.no_upstage,
                    ocr_backend=args.ocr_backend,
                    refresh_ocr=args.refresh_ocr,
                    retries=args.retries,
                    dry_run=args.dry_run,
                    out_format=args.format,
                    two_pass=args.two_pass,
                    patch_react=not args.no_patch_react,
                    react_rounds=args.react_rounds,
                    react_dy_threshold=args.react_dy_threshold,
                    grid_frame=args.grid_frame,
                    no_cot=args.no_cot,
                    hwp=hwp,
                )
            except Exception as ex:
                rec = {"doc": doc_id, "status": "error", "error": str(ex), "trace": traceback.format_exc()}
            records.append(rec)
            print(f"    → {rec['status']} ({rec.get('seconds', 0)}초)" + (f" | {rec.get('error', '')}" if rec.get("error") else ""))
    finally:
        if hwp is not None:
            hwp.quit()

    summary = {
        "exp": args.exp,
        "ran_at": datetime.now().isoformat(timespec="seconds"),
        "provider": args.provider,
        "model": args.model,
        "prompt": args.prompt,
        "use_upstage": not args.no_upstage,
        "retries": args.retries,
        "seconds": round(time.time() - t_all, 1),
        "records": records,
    }
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    ok_cnt = sum(1 for r in records if r["status"] == "ok")
    print(f"\n완료: {ok_cnt}/{len(records)}개 HWPX 생성 → {pred_dir}")


if __name__ == "__main__":
    main()
