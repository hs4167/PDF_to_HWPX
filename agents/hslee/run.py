"""pi harness 러너: 입력 PDF → (pi 에이전트) → 중간 산출물 JSON → (mapping/ir2hwpx.py) → HWPX

문서마다 격리된 작업 폴더를 만들고 거기에 입력 PDF·쪽 이미지·스키마만 넣은 뒤 pi를 실행한다.
pi는 그 폴더 안에서 read/write/edit만 쓸 수 있고(bash 없음), 저장소의 AGENTS.md·CLAUDE.md는 읽지 않는다.

    uv run agents/hslee/run.py --exp hslee_llmonly_1125 --provider anthropic --model claude-sonnet-5-5
    uv run agents/hslee/run.py --exp hslee_llmonly_1125 --provider openrouter --model anthropic/claude-sonnet-5.5 --docs resume_0
    uv run agents/hslee/run.py --exp test_dry --docs resume_0 --dry-run     # 작업 폴더·명령만 확인

출력
    results/{exp}/pred/{doc}.hwpx         평가 입력
    results/{exp}/work/{doc}/             작업 폴더 (ir.json, pi_events.jsonl, convert_errors.txt …)
    results/{exp}/agent_log.json          문서별 시간·토큰·비용·성공 여부, 코드 해시
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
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
GUARD = HERE / "extensions" / "sandbox_guard.ts"
TOOLS = "read,write,edit"          # 이번 단계(LLM만): pi 기본 도구 중 파일 읽기·쓰기만, bash 없음
# 작업 폴더는 저장소 밖에 둔다 (상위 폴더를 거슬러 올라가도 저장소·정답이 없게). 끝나면 results/{exp}/work/로 복사
RUN_ROOT = Path(os.environ.get("PDF2HWPX_RUN_ROOT", Path.home() / ".cache" / "pdf2hwpx_runs"))

# 그림: LLM은 잘라낼 수 없으므로 src에 "crop:p{쪽}:{x},{y},{w},{h}"(mm, 쪽 왼쪽 위 기준)를 쓰면 러너가 입력 PDF에서 잘라 준다
CROP_RE = re.compile(r"^crop:p(\d+):([\d.]+),([\d.]+),([\d.]+),([\d.]+)$")
MM = 72 / 25.4


def load_env():
    """pi에 넘길 최소 환경: 실행에 필요한 것 + API 키만 (다른 환경 변수·경로 정보는 넘기지 않음)"""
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
    env["PI_CODING_AGENT_DIR"] = str(HERE / "pi")   # 전역 ~/.pi 설정·확장·인증과 분리
    env["PI_ALLOWED_TOOLS"] = TOOLS                  # extensions/sandbox_guard.ts가 읽음
    env["PI_OFFLINE"] = "1"                          # 모델 목록 갱신 등 자동 네트워크 끔 (모델 호출은 됨)
    env["PI_SKIP_VERSION_CHECK"] = "1"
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


def pi_cmd(args, prompt: str, session_dir: Path) -> list:
    cmd = ["pi", "-p", "--mode", "json", "--session-dir", str(session_dir), "-nc", "-ne", "--no-mcp", "-na",
           "--tools", TOOLS, "-e", str(GUARD),
           "--system-prompt", str(HERE / "prompts" / f"{args.prompt}.md")]
    if args.provider:
        cmd += ["--provider", args.provider]
    if args.model:
        cmd += ["--model", args.model]
    if args.thinking:
        cmd += ["--thinking", args.thinking]
    return cmd + [prompt]


def usage_of(events_path: Path) -> dict:
    """pi JSON 이벤트에서 assistant 메시지 usage 합산 (형식이 바뀌어도 죽지 않게 느슨하게)"""
    tot = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "cost": 0.0, "turns": 0}
    seen = set()
    for line in events_path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") != "message_end":
            continue
        msg = ev.get("message") or {}
        u = msg.get("usage")
        if msg.get("role") != "assistant" or not isinstance(u, dict):
            continue
        key = (msg.get("timestamp"), json.dumps(u, sort_keys=True))
        if key in seen:
            continue
        seen.add(key)
        tot["turns"] += 1
        for k in ("input", "output", "cacheRead", "cacheWrite"):
            tot[k] += u.get(k) or 0
        c = u.get("cost")
        tot["cost"] += (c.get("total", 0) if isinstance(c, dict) else (c or 0)) or 0
    return tot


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


def export_trajectory(session_dir: Path, work: Path, env: dict):
    """pi 세션 파일을 work/session.jsonl로 옮기고 pi --export로 trajectory.html 생성 (브라우저로 열어 봄)"""
    files = sorted(session_dir.rglob("*.jsonl"), key=lambda f: f.stat().st_mtime) if session_dir.exists() else []
    if not files:
        return
    shutil.copy(files[-1], work / "session.jsonl")
    subprocess.run(["pi", "--export", str(work / "session.jsonl"), str(work / "trajectory.html")],
                   cwd=work, env=env, capture_output=True, timeout=120)
    shutil.rmtree(session_dir, ignore_errors=True)


def run_doc(args, doc: str, exp_dir: Path, env: dict) -> dict:
    work = RUN_ROOT / args.exp / doc
    rec = {"doc": doc, "ok": False}
    try:
        return _run_doc(args, doc, exp_dir, env, work, rec)
    finally:
        if not args.dry_run and work.exists():
            save_record(work, exp_dir / "work" / doc)


# 결과 폴더로 옮기지 않는 파일: 입력 PDF에서 다시 만들 수 있거나 저장소에 이미 있는 것
SKIP_COPY = ("input.pdf", "page_*.png", "schema.json", "example.json")


def save_record(work: Path, dst: Path):
    """작업 폴더에서 기록만 results/{exp}/work/{doc}/로 옮기고 임시 작업 폴더는 지운다 (results/*/work/는 gitignore)"""
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(work, dst, ignore=shutil.ignore_patterns(*SKIP_COPY))
    ev = dst / "pi_events.jsonl"
    if ev.is_file():   # 전체 내용은 session.jsonl에 있으므로 집계용 요약만 남김 (원본은 수 MB)
        slim = []
        for line in ev.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            m = e.get("message") or {}
            if e.get("type") == "message_end" and m.get("role") == "assistant":
                slim.append({"type": "message_end", "model": m.get("model"), "usage": m.get("usage"),
                             "stopReason": m.get("stopReason"), "errorMessage": m.get("errorMessage"),
                             "timestamp": m.get("timestamp")})
            elif e.get("type") == "tool_execution_end":
                slim.append({"type": "tool_execution_end", "toolName": e.get("toolName"),
                             "isError": e.get("isError"), "durationMs": e.get("durationMs")})
        ev.unlink()
        (dst / "pi_events_summary.jsonl").write_text(
            "".join(json.dumps(s, ensure_ascii=False) + "\n" for s in slim), encoding="utf-8")
    shutil.rmtree(work, ignore_errors=True)


def _run_doc(args, doc, exp_dir, env, work, rec) -> dict:
    n = prepare(doc, work, args.dpi)
    with fitz.open(work / "input.pdf") as pdf:
        r = pdf[0].rect
        page_info = f"{r.width / MM:.1f} × {r.height / MM:.1f} mm, {n}쪽"
    # 세션(trajectory)은 작업 폴더 밖 형제 폴더에 저장 → 에이전트가 읽지 못하고, 끝나면 work/{doc}/로 함께 복사
    session_dir = work.parent / f"{doc}.session"
    if session_dir.exists():
        shutil.rmtree(session_dir)
    cmd = pi_cmd(args, user_prompt(n, page_info), session_dir)
    if args.dry_run:
        print("  작업 폴더:", sorted(p.name for p in work.iterdir()))
        print("  명령:", " ".join(cmd[:-1]), repr(cmd[-1]))
        return {"doc": doc, "dry_run": "pi 실행 안 함"}

    t0 = time.time()
    with open(work / "pi_events.jsonl", "w", encoding="utf-8") as fo, open(work / "pi_stderr.txt", "w", encoding="utf-8") as fe:
        try:
            p = subprocess.run(cmd, cwd=work, env=env, stdout=fo, stderr=fe, text=True, timeout=args.timeout)
            rec["pi_exit"] = p.returncode
        except subprocess.TimeoutExpired:
            rec["pi_exit"] = "timeout"
    rec["seconds"] = round(time.time() - t0, 1)
    rec["usage"] = usage_of(work / "pi_events.jsonl")
    export_trajectory(session_dir, work, env)
    rec["guard_blocks"] = sum(1 for l in (work / "pi_stderr.txt").read_text(encoding="utf-8", errors="replace").splitlines()
                              if l.startswith("[guard]"))

    ir = work / "ir.json"
    if not ir.is_file():
        rec["error"] = "ir.json 없음"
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
    return rec


def main():
    ap = argparse.ArgumentParser(description="pi 에이전트로 입력 PDF → HWPX")
    ap.add_argument("--exp", required=True, help="실험 이름 {이름}_{방법}_{월일}")
    ap.add_argument("--split", default="dev", choices=["dev", "test"])
    ap.add_argument("--final-test", action="store_true", help="test 분할 사용 확인 (최종 평가에서 한 번만)")
    ap.add_argument("--docs", nargs="+", help="일부 문서만")
    ap.add_argument("--provider", help="anthropic | openrouter … (생략 시 pi/settings.json)")
    ap.add_argument("--model")
    ap.add_argument("--thinking", choices=["off", "minimal", "low", "medium", "high", "xhigh", "max"])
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
    if not args.dry_run and not shutil.which("pi"):
        sys.exit("pi가 없습니다: npm install -g --ignore-scripts @earendil-works/pi-coding-agent")

    exp_dir = ROOT / "results" / args.exp
    env = load_env()
    log = {"exp": args.exp, "started_at": datetime.now().isoformat(timespec="seconds"), "commit": git_hash(),
           "provider": args.provider, "model": args.model, "thinking": args.thinking, "prompt": args.prompt,
           "dpi": args.dpi, "split": args.split, "docs": []}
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
                      "cost_per_doc": round(sum(r.get("usage", {}).get("cost", 0) for r in log["docs"]) / len(docs), 4)}
    (exp_dir / "agent_log.json").write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    print("요약:", log["summary"])


if __name__ == "__main__":
    main()
