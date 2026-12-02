"""실험 러너: 문서 목록을 돌며 pi SDK 하네스(harness/agent.ts)를 문서마다 실행하고 기록을 모은다

문서 하나의 처리(준비 → LLM → 그림 잘라 넣기·변환)는 하네스가 고정 순서로 끝까지 하고, 각 단계는
trajectory.html에 [pipeline:*] 기록으로 함께 남는다. 고정 단계의 Python 코드는 pipeline.py.
에이전트는 저장소 밖 작업 폴더 안에서 read/write/edit만 쓸 수 있다 (bash 없음, 확장·스킬·지침 파일 없음).

    uv run --with-requirements agents/hslee/requirements.txt agents/hslee/run.py \\
        --exp hslee_compare_1130 --toolset compare --provider openrouter --model google/gemma-4-31b-it:free [--docs resume_0]
    ... --exp tmp_dry --docs resume_0 --dry-run          # 작업 폴더·하네스 설정만 확인
    ... --jobs 3                                          # 문서 3개를 동시에 (화면 줄 앞에 [문서])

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
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import pipeline  # noqa: E402  (dry-run에서만 직접 부름)

INPUTS = ROOT / "data" / "inputs"
HARNESS = HERE / "harness" / "agent.ts"
PIPELINE = HERE / "pipeline.py"
AGENT_DIR = HERE / "pi"                    # pi 인증·모델 캐시 (전역 ~/.pi와 분리)
MCP_SERVER = HERE / "mcp" / "server.py"    # 모델용 도구 MCP 서버 (FastMCP). pi에서 mcp__hwpx__<도구>
# 모델이 쓰는 도구 묶음. files = pi 기본 도구 중 파일 읽기·쓰기만(bash 없음), check = files + check_ir(MCP)
TOOLSETS = {"files": ["read", "write", "edit"],
            "check": ["read", "write", "edit", "mcp__hwpx__check_ir"],
            "compare": ["read", "write", "edit", "mcp__hwpx__check_ir", "mcp__hwpx__compare_pdf"],
            "render": ["read", "write", "edit", "mcp__hwpx__check_ir", "mcp__hwpx__render_pdf"]}
# 작업 폴더는 저장소 밖에 둔다 (상위 폴더를 거슬러 올라가도 저장소·정답이 없게). 끝나면 results/{exp}/work/로 복사
RUN_ROOT = Path(os.environ.get("PDF2HWPX_RUN_ROOT", Path.home() / ".cache" / "pdf2hwpx_runs"))
# 결과 폴더로 옮기지 않는 파일: 입력 PDF에서 다시 만들 수 있거나 저장소에 이미 있는 것
SKIP_COPY = ("input.pdf", "page_*.png", "page_*.jpg", "page_*.json", "schema.json", "example.json")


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


def harness_config(args, doc: str, work: Path, out: Path, exp_dir: Path) -> dict:
    return {"doc": doc, "inputPdf": str(INPUTS / f"{doc}.pdf"), "workDir": str(work), "outDir": str(out),
            "predPath": str(exp_dir / "pred" / f"{doc}.hwpx"), "dpi": args.dpi,
            "python": sys.executable, "pipelineScript": str(PIPELINE), "agentDir": str(AGENT_DIR),
            "mcpServer": str(MCP_SERVER) if args.toolset != "files" else None,
            "systemPromptPath": str(HERE / "prompts" / f"{args.prompt}.md"),
            "provider": args.provider, "model": args.model, "thinking": args.thinking,
            "tools": TOOLSETS[args.toolset], "timeoutSec": args.timeout, "retries": args.retries, "draft": args.draft,
            "pagePx": args.page_px, "maxRequestKb": args.max_request_kb}


def save_record(work: Path, out: Path, dst: Path):
    """작업 폴더(입력 사본 제외)와 하네스 기록(out)을 results/{exp}/work/{doc}/로 옮기고 임시 폴더는 지운다"""
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    if work.exists():
        shutil.copytree(work, dst, ignore=shutil.ignore_patterns(*SKIP_COPY), dirs_exist_ok=True)
    if out.exists():
        shutil.copytree(out, dst, ignore=shutil.ignore_patterns("session", "config.json"), dirs_exist_ok=True)
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(out, ignore_errors=True)


PRINT_LOCK = threading.Lock()
PROCS = set()                    # 실행 중인 하네스 (Ctrl+C 때 정리)
PROCS_LOCK = threading.Lock()


def say(doc: str, line: str):
    with PRINT_LOCK:
        print(f"[{doc}] {line}", flush=True)


def run_harness(doc: str, cfg_path: Path, out: Path, env: dict, timeout: int):
    """하네스 하나 실행. 진행 줄은 [문서]를 붙여 화면에, 같은 줄을 progress.log에. timeout초가 넘으면 끔"""
    with open(out / "harness_stderr.txt", "w", encoding="utf-8") as fe, \
            open(out / "progress.log", "w", encoding="utf-8") as fp:
        p = subprocess.Popen(["node", str(HARNESS), str(cfg_path)], cwd=HERE, env=env, stdout=subprocess.PIPE,
                             stderr=fe, text=True, start_new_session=True)     # 새 그룹: 끌 때 MCP 서버까지 함께
        with PROCS_LOCK:
            PROCS.add(p)
        killed = threading.Event()

        def kill():
            killed.set()
            _kill_group(p)
        timer = threading.Timer(timeout, kill)
        timer.start()
        try:
            for line in p.stdout:
                line = line.rstrip()
                if line:
                    fp.write(line + "\n")
                    fp.flush()
                    say(doc, line.strip())
            p.wait()
        finally:
            timer.cancel()
            with PROCS_LOCK:
                PROCS.discard(p)
        return "killed (timeout)" if killed.is_set() else p.returncode


def _descendants(pid: int) -> list:
    """pid 아래 모든 자손 프로세스 (MCP 서버는 하네스와 다른 프로세스 그룹으로 뜨므로 부모 관계로 찾음)"""
    out, todo = [], [pid]
    while todo:
        r = subprocess.run(["ps", "-o", "pid=", "--ppid", str(todo.pop())], capture_output=True, text=True)
        kids = [int(x) for x in r.stdout.split()]
        out += kids
        todo += kids
    return out


def _kill_group(p: subprocess.Popen):
    """하네스와 그 자손(MCP 서버, pipeline.py)을 모두 끔"""
    for pid in _descendants(p.pid)[::-1] + [p.pid]:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def run_doc(args, doc: str, exp_dir: Path, env: dict) -> dict:
    work = RUN_ROOT / args.exp / doc
    out = RUN_ROOT / args.exp / f"{doc}.out"         # 하네스 기록: 작업 폴더 밖이라 에이전트가 못 봄
    rec = {"doc": doc, "ok": False}
    try:
        return _run_doc(args, doc, exp_dir, env, work, out, rec)
    finally:
        if args.dry_run:
            shutil.rmtree(work, ignore_errors=True)
            shutil.rmtree(out, ignore_errors=True)
        elif work.exists() or out.exists():
            save_record(work, out, exp_dir / "work" / doc)


def _run_doc(args, doc, exp_dir, env, work, out, rec) -> dict:
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    cfg = harness_config(args, doc, work, out, exp_dir)
    (out / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.dry_run:
        prep = pipeline.prepare(INPUTS / f"{doc}.pdf", work, args.dpi, check_tool=args.toolset != "files",
                                compare_tool=args.toolset == "compare", render_tool=args.toolset == "render", draft=args.draft,
                                page_px=args.page_px)
        print("  작업 폴더:", prep["files"])
        print("  사용자 메시지:", prep["user_prompt"])
        print("  하네스 설정:", json.dumps(cfg, ensure_ascii=False, indent=2).replace("\n", "\n  "))
        return {"doc": doc, "dry_run": "하네스 실행 안 함"}

    # 하네스가 준비 → LLM → 변환을 모두 함. 진행 줄은 화면에 [문서]를 붙여, 오류 출력은 파일에.
    # LLM 시간 초과는 하네스가 먼저 중단하고 변환까지 마침. 이건 하네스가 멈췄을 때의 백스톱
    rec["harness_exit"] = run_harness(doc, out / "config.json", out, env, args.timeout + 600)
    res_file = out / "result.json"
    res = json.loads(res_file.read_text(encoding="utf-8")) if res_file.is_file() else {}
    for k in ("seconds", "steps", "turns", "stopReason", "usage", "guard_blocks", "responseModel", "error"):
        if res.get(k) is not None:
            rec[k] = res[k]
    rec["crops"] = (res.get("convert") or {}).get("crops")
    if (res.get("convert") or {}).get("fallback"):
        rec["fallback"] = res["convert"]["fallback"]            # LLM 결과가 변환에 실패해 규칙 초안으로 변환함
    rec["ok"] = bool(res.get("ok"))
    if not res:
        rec["error"] = "하네스 결과 없음 (harness_stderr.txt 확인)"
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
    ap.add_argument("--toolset", default="check", choices=list(TOOLSETS),
                    help="모델이 쓰는 도구: files = read·write·edit, check = + check_ir(MCP), compare = + check_ir·compare_pdf(MCP), render = + check_ir·render_pdf(MCP, Windows 한글)")
    ap.add_argument("--prompt", default="base", help="prompts/{이름}.md (llm_only = 쪽 정보 JSON 없던 때)")
    ap.add_argument("--dpi", type=int, default=300, help="에이전트에 보여 줄 쪽 이미지 DPI")
    ap.add_argument("--timeout", type=int, default=1800, help="문서당 초")
    ap.add_argument("--retries", type=int, default=8, help="모델 호출 오류(429 등) 재시도 횟수 (10초부터 두 배, 최대 2분 간격)")
    ap.add_argument("--jobs", type=int, default=1, help="동시에 처리할 문서 수 (무료 모델은 429가 늘 수 있어 2~3 권장)")
    ap.add_argument("--stagger", type=float, default=15, help="동시 실행 때 처음 문서들 사이의 시작 간격(초), 요청이 한꺼번에 몰리지 않게")
    ap.add_argument("--draft", action="store_true", help="ir.json 초안을 규칙으로 만들어 두고 LLM은 고치기만 (draft.py, --prompt draft와 함께)")
    ap.add_argument("--page-px", type=int, help="쪽 이미지를 긴 변 이 픽셀의 흑백 JPEG로 (요청 크기 제한이 있는 서버용, 예: 1600)")
    ap.add_argument("--max-request-kb", type=int, help="모델 요청 하나의 최대 크기(KB). 넘으면 앞 차례 이미지·도구 결과부터 생략 (학교 프록시 1MB → 900)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    # Ctrl+C·종료 신호를 받으면 바로 정리하고 끝냄 (백그라운드로 띄우면 SIGINT가 무시된 채 시작되므로 기본값으로 되돌림)
    signal.signal(signal.SIGINT, signal.default_int_handler)

    def _term(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, _term)

    if args.split == "test" and not args.final_test:
        sys.exit("test 분할은 최종 평가에서 한 번만 씁니다. 정말이면 --final-test를 붙이세요")
    split = json.loads((ROOT / "data" / "split.json").read_text(encoding="utf-8"))
    docs = args.docs or split[args.split]
    missing = [d for d in docs if not (INPUTS / f"{d}.pdf").is_file()]
    if missing:
        sys.exit(f"입력 PDF 없음: {missing} (data/inputs/)")
    if not args.dry_run:
        if not (args.provider and args.model):
            sys.exit("--provider와 --model을 지정하세요 (예: --provider openrouter --model google/gemma-4-31b-it:free)")
        if not shutil.which("node"):
            sys.exit("node가 없습니다 (Node 22.19 이상)")
        if not (HARNESS.parent / "node_modules" / "@earendil-works" / "pi-coding-agent").is_dir():
            sys.exit(f"하네스 패키지가 없습니다: cd {HARNESS.parent} && npm install --ignore-scripts")

    exp_dir = ROOT / "results" / args.exp
    AGENT_DIR.mkdir(exist_ok=True)
    env = load_env()
    log = {"exp": args.exp, "started_at": datetime.now().isoformat(timespec="seconds"), "commit": git_hash(),
           "harness": "pi SDK (agents/hslee/harness/agent.ts)", "provider": args.provider, "model": args.model,
           "thinking": args.thinking, "prompt": args.prompt, "toolset": args.toolset, "tools": TOOLSETS[args.toolset], "dpi": args.dpi,
           "split": args.split, "jobs": args.jobs, "draft": args.draft, "page_px": args.page_px,
           "max_request_kb": args.max_request_kb, "docs": []}
    t0 = time.time()
    log_lock = threading.Lock()

    def write_log(final=False):
        """문서가 끝날 때마다 agent_log.json 갱신 (중간에 멈춰도 기록이 남게). 문서 순서는 입력 순서대로"""
        order = {d: i for i, d in enumerate(docs)}
        recs = sorted(log["docs"], key=lambda r: order.get(r["doc"], 0))
        done = [r for r in recs if "dry_run" not in r]
        n = max(1, len(done))
        log["docs"] = recs
        log["summary"] = {"ok": sum(1 for r in done if r["ok"]), "done": len(done), "total": len(docs),
                          "seconds_per_doc": round(sum(r.get("seconds", 0) for r in done) / n, 1),
                          "cost_per_doc": round(sum((r.get("usage") or {}).get("cost", 0) for r in done) / n, 4),
                          "wall_seconds": round(time.time() - t0, 1), "finished": final}
        exp_dir.mkdir(parents=True, exist_ok=True)
        (exp_dir / "agent_log.json").write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")

    def one(i, d):
        if args.jobs > 1 and i < args.jobs and args.stagger > 0:
            time.sleep(i * args.stagger)             # 처음 묶음은 시간차를 두고 시작 (429 몰림 방지)
        say(d, "시작")
        rec = run_doc(args, d, exp_dir, env)
        say(d, "끝: " + str({k: v for k, v in rec.items() if k not in ("doc", "steps", "usage")}))
        with log_lock:
            log["docs"].append(rec)
            if not args.dry_run:
                write_log()
        return rec

    # with 블록을 쓰지 않음: with를 빠져나가면 진행 중인 문서가 끝날 때까지 기다려 Ctrl+C가 바로 듣지 않음
    ex = ThreadPoolExecutor(max_workers=max(1, args.jobs))
    try:
        futs = [ex.submit(one, i, d) for i, d in enumerate(docs)]
        for f in as_completed(futs):
            f.result()
        ex.shutdown()
    except KeyboardInterrupt:
        with PRINT_LOCK:
            print("\n중단: 실행 중인 하네스와 MCP 서버를 정리합니다", flush=True)
        with PROCS_LOCK:
            for p in list(PROCS):
                _kill_group(p)
        os._exit(130)                                # 남은 대기 작업을 기다리지 않음
    if args.dry_run:
        return
    write_log(final=True)
    print("요약:", log["summary"])


if __name__ == "__main__":
    main()
