"""실험 1·2·3 실행기: 입력 PDF → Gemini → header.xml·section0.xml → HWPX

  python agents/sun/run.py --variant direct --exp sun_direct_1126            # 처음 5개
  python agents/sun/run.py --variant direct --exp sun_direct_1126 --docs rest  # 개발용 나머지 5개
  python agents/sun/run.py --variant cot    --exp sun_cot_1126 --docs dev      # 개발용 10개 전부
  python agents/sun/run.py --variant ocr    --exp sun_ocr_1126 --docs exam_1 paper_0

variant 차이는 프롬프트 파일(prompts/{variant}.md)과, ocr일 때 OCR 결과 블록 추가뿐이다.
입력은 data/inputs/{문서}.pdf만 읽는다. 출력은 results/{exp}/pred/{문서}.hwpx,
과정 기록은 results/{exp}/work/{문서}/, 요약은 results/{exp}/agent_log.json.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hwpx_build  # noqa: E402
from llm import GeminiClient, Turn  # noqa: E402

REPO = HERE.parents[1]
INPUTS = REPO / "data" / "inputs"
RESULTS = REPO / "results"
SPLIT = json.loads((REPO / "data" / "split.json").read_text(encoding="utf-8"))

FIRST5 = ["exam_1", "paper_0", "legal_0", "resume_0", "report_0"]
DEV = SPLIT["dev"]
REST = [d for d in DEV if d not in FIRST5]
VARIANTS = ("direct", "cot", "ocr")


def resolve_docs(names: list[str], final_test: bool) -> list[str]:
    if names == ["first5"]:
        docs = FIRST5
    elif names == ["rest"]:
        docs = REST
    elif names == ["dev"]:
        docs = DEV
    else:
        docs = names
    bad = [d for d in docs if d in SPLIT["test"]]
    if bad and not final_test:
        sys.exit(f"평가용(test) 문서는 최종 평가에서만 씁니다: {bad}  (--final-test 필요)")
    missing = [d for d in docs if not (INPUTS / f"{d}.pdf").is_file()]
    if missing:
        sys.exit(f"입력 PDF가 없습니다: {[str(INPUTS / f'{d}.pdf') for d in missing]}")
    return docs


def pdf_info(pdf_path: Path) -> dict:
    with pymupdf.open(pdf_path) as doc:
        p = doc[0]
        return {
            "pages": len(doc),
            "width_mm": round(p.rect.width * 25.4 / 72, 1),
            "height_mm": round(p.rect.height * 25.4 / 72, 1),
        }


def build_user_prompt(doc: str, info: dict, template: dict[str, str], ocr_text: str | None) -> str:
    parts = [
        "## 문서 정보",
        f"- 파일: {doc}.pdf (첨부)",
        f"- 쪽 수: {info['pages']}",
        f"- 용지 크기: {info['width_mm']} × {info['height_mm']} mm",
    ]
    if ocr_text:
        parts += ["", "## 외부 OCR 결과", ocr_text]
    parts += [
        "",
        "## 빈 HWPX 문서 (이 두 파일을 바탕으로 작성)",
        "### header.xml",
        "```xml",
        template["header.xml"],
        "```",
        "### section0.xml",
        "```xml",
        template["section0.xml"],
        "```",
        "",
        "첨부한 PDF를 복원한 header.xml과 section0.xml을 출력 형식대로 작성하세요.",
    ]
    return "\n".join(parts)


def retry_prompt(problems: list[str]) -> str:
    return "\n".join(
        ["방금 출력한 파일에 다음 문제가 있어 HWPX로 묶을 수 없습니다."]
        + [f"- {p}" for p in problems]
        + ["", "문제를 고쳐서 header.xml과 section0.xml 전체를 출력 형식대로 다시 출력하세요."]
    )


def git_commit() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, text=True).strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def run_doc(doc: str, args, client: GeminiClient | None, system_prompt: str, template: dict[str, str]) -> dict:
    exp_dir = RESULTS / args.exp
    pred = exp_dir / "pred" / f"{doc}.hwpx"
    work = exp_dir / "work" / doc
    work.mkdir(parents=True, exist_ok=True)
    pdf_path = INPUTS / f"{doc}.pdf"
    info = pdf_info(pdf_path)
    rec: dict = {"doc": doc, "pages": info["pages"], "ok": False, "attempts": 0, "calls": []}

    ocr_text = None
    if args.variant == "ocr":
        from ocr import ocr_context

        ocr_text = ocr_context(pdf_path, refresh=args.refresh_ocr)
        (work / "ocr.txt").write_text(ocr_text, encoding="utf-8")

    user_prompt = build_user_prompt(doc, info, template, ocr_text)
    (work / "prompt_system.md").write_text(system_prompt, encoding="utf-8")
    (work / "prompt_user.md").write_text(user_prompt, encoding="utf-8")
    if args.dry_run:
        rec["dry_run"] = True
        return rec

    turns = [Turn("user", [("application/pdf", pdf_path.read_bytes()), user_prompt])]
    t0 = time.time()
    files: dict[str, str | None] = {}
    problems: list[str] = []
    for attempt in range(1, args.max_retries + 2):
        rec["attempts"] = attempt
        print(f"  [{doc}] 호출 {attempt} …", flush=True)
        res = client.generate(system_prompt, turns)
        (work / f"response_{attempt}.txt").write_text(res.text, encoding="utf-8")
        rec["calls"].append(
            {
                "seconds": res.seconds,
                "input_tokens": res.input_tokens,
                "output_tokens": res.output_tokens,
                "thinking_tokens": res.thinking_tokens,
                "cost_usd": res.cost_usd(),
                "finish_reason": res.finish_reason,
            }
        )
        files = hwpx_build.extract_files(res.text)
        problems = hwpx_build.validate(files["header.xml"], files["section0.xml"])
        for name in ("header.xml", "section0.xml"):
            if files.get(name):
                (work / f"{name.replace('.xml', '')}_{attempt}.xml").write_text(files[name], encoding="utf-8")
        if not problems:
            break
        (work / f"problems_{attempt}.txt").write_text("\n".join(problems), encoding="utf-8")
        print(f"  [{doc}] 문제 {len(problems)}개: {problems[0][:120]}", flush=True)
        turns.append(Turn("model", [res.text]))
        turns.append(Turn("user", [retry_prompt(problems)]))

    rec["seconds"] = round(time.time() - t0, 1)
    rec["problems"] = problems
    if problems:
        print(f"  [{doc}] 실패: HWPX를 만들지 못함 ({len(problems)}개 문제)")
        return rec
    header_xml, section_xml = hwpx_build.finalize(files["header.xml"], files["section0.xml"])
    hwpx_build.build_hwpx(header_xml, section_xml, pred)
    rec["ok"] = True
    rec["pred"] = str(pred.relative_to(REPO))
    print(f"  [{doc}] 완료 → {rec['pred']} ({rec['seconds']}s)")
    return rec


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--variant", choices=VARIANTS, required=True)
    ap.add_argument("--exp", required=True, help="실험 이름 (results/{exp}/)")
    ap.add_argument("--docs", nargs="+", default=["first5"], help="first5 | rest | dev | 문서 이름들")
    ap.add_argument("--model", default="gemini-3.6-flash")
    ap.add_argument("--thinking-level", default="MEDIUM", help="LOW | MEDIUM | HIGH | none")
    ap.add_argument("--temperature", type=float, default=None)
    ap.add_argument("--max-output-tokens", type=int, default=65536)
    ap.add_argument("--max-retries", type=int, default=1, help="검사 실패 시 고쳐 달라고 다시 부르는 횟수")
    ap.add_argument("--overwrite", action="store_true", help="이미 있는 pred도 다시 만듦")
    ap.add_argument("--refresh-ocr", action="store_true", help="OCR 캐시를 무시하고 다시 호출")
    ap.add_argument("--dry-run", action="store_true", help="프롬프트만 만들고 모델은 부르지 않음")
    ap.add_argument("--final-test", action="store_true")
    args = ap.parse_args()

    docs = resolve_docs(args.docs, args.final_test)
    system_prompt = (HERE / "prompts" / f"{args.variant}.md").read_text(encoding="utf-8")
    template = hwpx_build.template_parts()
    thinking = None if args.thinking_level.lower() == "none" else args.thinking_level
    client = None
    if not args.dry_run:
        client = GeminiClient(
            model=args.model,
            thinking_level=thinking,
            temperature=args.temperature,
            max_output_tokens=args.max_output_tokens,
        )

    exp_dir = RESULTS / args.exp
    log_path = exp_dir / "agent_log.json"
    log = json.loads(log_path.read_text(encoding="utf-8")) if log_path.is_file() else {"docs": {}}
    log.update(
        {
            "exp": args.exp,
            "variant": args.variant,
            "model": args.model,
            "thinking_level": thinking,
            "temperature": args.temperature,
            "max_output_tokens": args.max_output_tokens,
            "max_retries": args.max_retries,
            "code_commit": git_commit(),
            "price_note": "cost_usd는 공식 요금표(2026-11 기준, llm.py PRICES_USD_PER_M) 또는 서드파티 집계로 계산한 추정치",
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
    )
    print(f"실험 {args.exp} ({args.variant}, {args.model}, thinking={thinking}) 문서 {len(docs)}개")

    for doc in docs:
        pred = exp_dir / "pred" / f"{doc}.hwpx"
        if pred.is_file() and not args.overwrite and not args.dry_run:
            print(f"  [{doc}] 이미 있음 → 건너뜀 (--overwrite로 다시)")
            continue
        try:
            rec = run_doc(doc, args, client, system_prompt, template)
        except Exception as e:  # noqa: BLE001 - 한 문서 실패가 전체를 멈추지 않게
            rec = {"doc": doc, "ok": False, "error": f"{type(e).__name__}: {e}"}
            print(f"  [{doc}] 오류: {rec['error']}")
        log["docs"][doc] = rec
        exp_dir.mkdir(parents=True, exist_ok=True)
        log_path.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")

    done = [d for d, r in log["docs"].items() if r.get("ok")]
    cost = sum(c.get("cost_usd") or 0 for r in log["docs"].values() for c in r.get("calls", []))
    secs = sum(r.get("seconds", 0) for r in log["docs"].values())
    print(f"완료 {len(done)}/{len(log['docs'])}  총 {secs:.0f}s  추정 비용 ${cost:.2f}  → {log_path.relative_to(REPO)}")


if __name__ == "__main__":
    main()
