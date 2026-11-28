"""실험 러너: 입력 PDF → (pi SDK 하네스) → 중간 산출물 JSON → (mapping/ir2hwpx.py) → HWPX

문서마다 저장소 밖에 작업 폴더를 만들어 입력 PDF·쪽 이미지·스키마만 넣고, harness/agent.ts(pi SDK)를
문서마다 프로세스 하나로 실행한다. 에이전트는 그 폴더 안에서 read/write/edit만 쓸 수 있고(bash 없음),
저장소의 AGENTS.md·CLAUDE.md·확장·스킬은 불러오지 않는다 (설정은 harness/agent.ts 코드에 있음).

    uv run --with-requirements agents/hslee/requirements.txt agents/hslee/run.py \\
        --exp hslee_llmonly_1128 --provider openrouter --model anthropic/claude-sonnet-5.5 [--docs resume_0]
    ... --exp tmp_dry --docs resume_0 --dry-run          # 작업 폴더·하네스 설정만 확인

출력
    results/{exp}/pred/{doc}.hwpx       평가 입력
    results/{exp}/work/{doc}/           기록 (trajectory.html, session.jsonl, result.json, ir.json, convert_errors.txt …)
    results/{exp}/agent_log.json        문서별 시간·토큰·비용·성공 여부, 코드 해시
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pymupdf as fitz

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "mapping"))
from ir2hwpx import convert  # noqa: E402

SCHEMA = ROOT / "mapping" / "schema" / "ir_v0.2.schema.json"
EXAMPLE = ROOT / "mapping" / "schema" / "example_v0.2.json"
INPUTS = ROOT / "data" / "inputs"
HARNESS = HERE / "harness" / "agent.ts"
AGENT_DIR = HERE / "pi"                    # pi 인증·모델 캐시 (전역 ~/.pi와 분리)
TOOLS = ["read", "write", "edit"]          # 이번 단계(LLM만): pi 기본 도구 중 파일 읽기·쓰기만, bash 없음
# 작업 폴더는 저장소 밖에 둔다 (상위 폴더를 거슬러 올라가도 저장소·정답이 없게). 끝나면 results/{exp}/work/로 복사
RUN_ROOT = Path(os.environ.get("PDF2HWPX_RUN_ROOT", Path.home() / ".cache" / "pdf2hwpx_runs"))
# 결과 폴더로 옮기지 않는 파일: 입력 PDF에서 다시 만들 수 있거나 저장소에 이미 있는 것
SKIP_COPY = ("input.pdf", "page_*.png", "schema.json", "example.json")

# 그림: LLM은 잘라낼 수 없으므로 src에 "crop:p{쪽}:{x},{y},{w},{h}"(mm, 쪽 왼쪽 위 기준)를 쓰면 러너가 입력 PDF에서 잘라 준다
CROP_RE = re.compile(r"^crop:p(\d+):([\d.]+),([\d.]+),([\d.]+),([\d.]+)$")
MM = 72 / 25.4


def load_env():
    """하네스에 넘길 최소 환경: 실행에 필요한 것 + API 키만 (다른 환경 변수·경로 정보는 넘기지 않음)"""
    keys = {k: v for k, v in os.environ.items() if k.endswith("_API_KEY")}
    f = ROOT / ".env"
    if f.is_file():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if k.strip().endswith("_API_KEY"):
                    keys.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TERM") if k in os.environ}
    env.update(keys)
    env["PI_CODING_AGENT_DIR"] = str(AGENT_DIR)
    env["PI_OFFLINE"] = "1"                          # 모델 목록 갱신 등 자동 네트워크 끔 (모델 호출은 됨)
    env["PI_SKIP_VERSION_CHECK"] = "1"
    env["NODE_NO_WARNINGS"] = "1"                    # Node의 TS 실행 실험 기능 경고 숨김
    return env


def git_hash():
    try:
        h = subprocess.run(["git", "log", "-1", "--format=%h"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "agents/hslee", "mapping"], cwd=ROOT,
                               capture_output=True, text=True).stdout.strip()
        return h + ("-dirty" if dirty else "")
    except OSError:
        return None


def prepare(doc: str, work: Path, dpi: int) -> int:
    """작업 폴더에 입력 PDF·쪽 PNG·스키마만 둔다. 쪽 수 반환"""
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    shutil.copy(INPUTS / f"{doc}.pdf", work / "input.pdf")
    shutil.copy(SCHEMA, work / "schema.json")
    shutil.copy(EXAMPLE, work / "example.json")
    with fitz.open(work / "input.pdf") as pdf:
        for i, page in enumerate(pdf, 1):
            page.get_pixmap(dpi=dpi).save(work / f"page_{i}.png")
        return len(pdf)


def user_prompt(n_pages: int, page_info: str) -> str:
    pages = ", ".join(f"page_{i}.png" for i in range(1, n_pages + 1))
    return (f"이 폴더의 쪽 이미지({pages})를 read 도구로 모두 보고, schema.json(JSON 스키마)과 example.json을 참고해 "
            f"원본과 같은 모양의 문서를 ir.json으로 작성하라. 쪽 크기: {page_info}. "
            f"끝나면 ir.json이 schema.json에 맞는지 다시 읽어 확인하라.")


def harness_config(args, work: Path, out: Path, prompt: str) -> dict:
    return {"workDir": str(work), "outDir": str(out), "agentDir": str(AGENT_DIR),
            "systemPromptPath": str(HERE / "prompts" / f"{args.prompt}.md"), "userPrompt": prompt,
            "provider": args.provider, "model": args.model, "thinking": args.thinking,
            "tools": TOOLS, "timeoutSec": args.timeout}


def resolve_crops(ir_path: Path, pdf_path: Path, dpi: int) -> int:
    """image.src의 crop: 표기를 실제 PNG로 바꿔 ir_resolved.json에 저장. 잘라낸 개수 반환"""
    doc = json.loads(ir_path.read_text(encoding="utf-8"))
    out_dir = ir_path.parent / "crops"
    n = 0
    with fitz.open(pdf_path) as pdf:
        def walk(o):
            nonlocal n
            if isinstance(o, dict):
                im = o.get("image")
                if isinstance(im, dict) and isinstance(im.get("src"), str):
                    m = CROP_RE.match(im["src"].strip())
                    if m and 1 <= int(m[1]) <= len(pdf):
                        x, y, w, h = (float(v) * MM for v in m.groups()[1:])
                        out_dir.mkdir(exist_ok=True)
                        n += 1
                        name = f"crops/img_{n}.png"
                        pdf[int(m[1]) - 1].get_pixmap(dpi=dpi, clip=fitz.Rect(x, y, x + w, y + h)).save(ir_path.parent / name)
                        im["src"] = name
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(doc)
    (ir_path.parent / "ir_resolved.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return n


def save_record(work: Path, out: Path, dst: Path):
    """작업 폴더(입력 사본 제외)와 하네스 기록(out)을 results/{exp}/work/{doc}/로 옮기고 임시 폴더는 지운다"""
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(work, dst, ignore=shutil.ignore_patterns(*SKIP_COPY))
    if out.exists():
        shutil.copytree(out, dst, ignore=shutil.ignore_patterns("session", "config.json"), dirs_exist_ok=True)
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(out, ignore_errors=True)


def run_doc(args, doc: str, exp_dir: Path, env: dict) -> dict:
    work = RUN_ROOT / args.exp / doc
    out = RUN_ROOT / args.exp / f"{doc}.out"         # 하네스 기록: 작업 폴더 밖이라 에이전트가 못 봄
    rec = {"doc": doc, "ok": False}
    try:
        return _run_doc(args, doc, exp_dir, env, work, out, rec)
    finally:
        if not args.dry_run and work.exists():
            save_record(work, out, exp_dir / "work" / doc)


def _run_doc(args, doc, exp_dir, env, work, out, rec) -> dict:
    n = prepare(doc, work, args.dpi)
    with fitz.open(work / "input.pdf") as pdf:
        r = pdf[0].rect
        page_info = f"{r.width / MM:.1f} × {r.height / MM:.1f} mm, {n}쪽"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    cfg = harness_config(args, work, out, user_prompt(n, page_info))
    (out / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.dry_run:
        print("  작업 폴더:", sorted(p.name for p in work.iterdir()))
        print("  하네스 설정:", json.dumps(cfg, ensure_ascii=False, indent=2).replace("\n", "\n  "))
        return {"doc": doc, "dry_run": "하네스 실행 안 함"}

    # 하네스: 진행 줄은 화면에 바로, 오류 출력은 파일에. 시간 초과는 하네스가 먼저 중단하고, 이건 백스톱
    with open(out / "harness_stderr.txt", "w", encoding="utf-8") as fe:
        try:
            p = subprocess.run(["node", str(HARNESS), str(out / "config.json")], cwd=work, env=env,
                               stderr=fe, text=True, timeout=args.timeout + 60)
            rec["harness_exit"] = p.returncode
        except subprocess.TimeoutExpired:
            rec["harness_exit"] = "killed (timeout)"
    res_file = out / "result.json"
    res = json.loads(res_file.read_text(encoding="utf-8")) if res_file.is_file() else {}
    for k in ("seconds", "turns", "stopReason", "usage", "guard_blocks", "responseModel"):
        if k in res:
            rec[k] = res[k]
    if res.get("stopReason") == "timeout":
        rec["error"] = f"시간 초과 ({args.timeout}초)"
    elif res.get("error") or not res:
        rec["error"] = res.get("error") or "하네스 결과 없음 (harness_stderr.txt 확인)"

    ir = work / "ir.json"
    if not ir.is_file():
        rec["error"] = rec.get("error") or "ir.json 없음"
        return rec
    try:
        rec["crops"] = resolve_crops(ir, work / "input.pdf", 300)
        errs = convert(work / "ir_resolved.json", exp_dir / "pred" / f"{doc}.hwpx", work)
    except Exception as e:  # JSON 문법 오류 등
        errs = [f"{type(e).__name__}: {e}"]
    if errs:
        (work / "convert_errors.txt").write_text("\n".join(errs), encoding="utf-8")
        rec["error"] = f"변환 오류 {len(errs)}개"
        return rec
    rec["ok"] = True
    rec.pop("error", None)
    return rec


def main():
    ap = argparse.ArgumentParser(description="pi SDK 하네스로 입력 PDF → HWPX")
    ap.add_argument("--exp", required=True, help="실험 이름 {이름}_{방법}_{월일}")
    ap.add_argument("--split", default="dev", choices=["dev", "test"])
    ap.add_argument("--final-test", action="store_true", help="test 분할 사용 확인 (최종 평가에서 한 번만)")
    ap.add_argument("--docs", nargs="+", help="일부 문서만")
    ap.add_argument("--provider", help="anthropic | openrouter …")
    ap.add_argument("--model", help="provider 안 모델 id (pi --list-models 로 확인)")
    ap.add_argument("--thinking", default="medium", choices=["off", "minimal", "low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--prompt", default="llm_only", help="prompts/{이름}.md")
    ap.add_argument("--dpi", type=int, default=300, help="에이전트에 보여 줄 쪽 이미지 DPI")
    ap.add_argument("--timeout", type=int, default=1800, help="문서당 초")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.split == "test" and not args.final_test:
        sys.exit("test 분할은 최종 평가에서 한 번만 씁니다. 정말이면 --final-test를 붙이세요")
    split = json.loads((ROOT / "data" / "split.json").read_text(encoding="utf-8"))
    docs = args.docs or split[args.split]
    missing = [d for d in docs if not (INPUTS / f"{d}.pdf").is_file()]
    if missing:
        sys.exit(f"입력 PDF 없음: {missing} (data/inputs/)")
    if not args.dry_run:
        if not (args.provider and args.model):
            sys.exit("--provider와 --model을 지정하세요 (예: --provider openrouter --model anthropic/claude-sonnet-5.5)")
        if not shutil.which("node"):
            sys.exit("node가 없습니다 (Node 22.19 이상)")
        if not (HARNESS.parent / "node_modules" / "@earendil-works" / "pi-coding-agent").is_dir():
            sys.exit(f"하네스 패키지가 없습니다: cd {HARNESS.parent} && npm install --ignore-scripts")

    exp_dir = ROOT / "results" / args.exp
    AGENT_DIR.mkdir(exist_ok=True)
    env = load_env()
    log = {"exp": args.exp, "started_at": datetime.now().isoformat(timespec="seconds"), "commit": git_hash(),
           "harness": "pi SDK (agents/hslee/harness/agent.ts)", "provider": args.provider, "model": args.model,
           "thinking": args.thinking, "prompt": args.prompt, "tools": TOOLS, "dpi": args.dpi,
           "split": args.split, "docs": []}
    for d in docs:
        print(f"[{d}]", flush=True)
        rec = run_doc(args, d, exp_dir, env)
        log["docs"].append(rec)
        print("  ", {k: v for k, v in rec.items() if k != "doc"}, flush=True)
    if args.dry_run:
        return
    ok = [r for r in log["docs"] if r["ok"]]
    log["summary"] = {"ok": len(ok), "total": len(docs),
                      "seconds_per_doc": round(sum(r.get("seconds", 0) for r in log["docs"]) / len(docs), 1),
                      "cost_per_doc": round(sum((r.get("usage") or {}).get("cost", 0) for r in log["docs"]) / len(docs), 4)}
    exp_dir.mkdir(parents=True, exist_ok=True)
    (exp_dir / "agent_log.json").write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    print("요약:", log["summary"])


if __name__ == "__main__":
    main()
