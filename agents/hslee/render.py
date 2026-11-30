"""render_pdf: ir.json → HWPX → (Windows 한글) PDF → 입력 PDF와 비교 (정답 사용 안 함)

평가 코드와 같은 한글 렌더링으로 실제 배치(줄 나눔·쪽 넘침·위치)를 보고, 입력 PDF와 글자 위치를 맞대어 차이를 알려 준다.
MCP 도구 render_pdf가 쓴다. WSL에서 Windows 쪽 conda 파이썬(pdf_to_hwpx)을 불러 한글 COM을 쓴다.

    python render.py 작업폴더          # 시험용: 결과를 출력

흐름:
    1. 작업 폴더 ir.json → (pipeline: 그림 잘라내기 → ir2hwpx) 임시 HWPX
    2. Windows 담당 프로세스(render_daemon.py, eval/render.py 사본)가 없으면 띄움. 한글을 숨김 상태로 한 번만 켜 두고 재사용
       (렌더링마다 한글을 켜면 창이 잠깐 만들어지며 포커스를 가져가 전체 화면 프로그램이 내려감). 30분 동안 요청이 없으면 종료
    3. HWPX를 Windows 임시 폴더의 jobs/에 요청 파일과 함께 넣고 결과를 기다림 (담당 프로세스가 차례로 처리)
    4. 렌더링 PDF와 입력 PDF 비교: 쪽 수, 글자 위치(순서대로 맞댐), 위치가 바뀌기 시작하는 줄, 겹쳐 그린 그림
       → 작업 폴더에 render_page_k.png(렌더링), render_diff_k.png(빨강 = 입력에만, 파랑 = 렌더링에만, 검정 = 겹침)
"""
import difflib
import fcntl
import json
import os
import shutil
import statistics as st
import subprocess
import sys
import tempfile
import time
import uuid
from glob import glob
from pathlib import Path

import pymupdf as fitz

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import pipeline  # noqa: E402

START_LOCK = Path("/tmp/pdf2hwpx_render_start.lock")   # 담당 프로세스를 하나만 띄우도록
PT2MM = 25.4 / 72
DIFF_DPI = 100


def windows_python() -> str:
    p = os.environ.get("PDF2HWPX_WIN_PYTHON")
    if p and Path(p).is_file():
        return p
    hits = glob("/mnt/c/Users/*/miniconda3/envs/pdf_to_hwpx/python.exe") + \
        glob("/mnt/c/Users/*/anaconda3/envs/pdf_to_hwpx/python.exe")
    if not hits:
        raise RuntimeError("Windows 파이썬(conda pdf_to_hwpx)을 찾지 못함. PDF2HWPX_WIN_PYTHON으로 경로를 주세요")
    return hits[0]


def wslpath(p, to_windows=True) -> str:
    return subprocess.run(["wslpath", "-w" if to_windows else "-u", str(p)], capture_output=True, text=True,
                          check=True).stdout.strip()


def windows_temp() -> Path:
    out = subprocess.run(["cmd.exe", "/c", "echo %TEMP%"], capture_output=True, text=True, timeout=20,
                         cwd="/mnt/c").stdout.strip().splitlines()[-1].strip()
    return Path(wslpath(out, to_windows=False)) / "pdf2hwpx_render"


def build_hwpx(work: Path, out: Path) -> list:
    """작업 폴더를 바꾸지 않고 임시 폴더에서 최종 변환과 같은 방법으로 HWPX (check와 같음)"""
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        shutil.copy(work / "ir.json", t / "ir.json")
        if (work / "crops").is_dir():
            shutil.copytree(work / "crops", t / "crops")
        try:
            pipeline.resolve_crops(t / "ir.json", work / "input.pdf")
            return pipeline.ir2hwpx_convert(t / "ir_resolved.json", out, t)
        except Exception as e:
            return [f"{type(e).__name__}: {e}"]


IDLE_SEC = int(os.environ.get("PDF2HWPX_RENDER_IDLE", 1800))  # 요청이 없으면 이만큼(초) 뒤 담당 프로세스·한글 종료 (기본 30분)


def _alive(base: Path, fresh=5.0):
    """담당 프로세스가 살아 있으면 pid (표시 파일이 fresh초 안에 갱신됨)"""
    f = base / "daemon.alive"
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        return d.get("pid") if time.time() - d.get("time", 0) < fresh else None
    except (OSError, json.JSONDecodeError):
        return None


def ensure_daemon(base: Path, wait=90) -> None:
    """Windows 담당 프로세스(render_daemon.py)가 없으면 띄운다. 여러 MCP 서버가 동시에 불러도 하나만"""
    base.mkdir(parents=True, exist_ok=True)
    START_LOCK.touch(exist_ok=True)
    with open(START_LOCK) as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        if _alive(base):
            return
        bin_dir = base / "bin"
        bin_dir.mkdir(exist_ok=True)
        shutil.copy(HERE / "render_daemon.py", bin_dir / "render_daemon.py")
        shutil.copy(ROOT / "eval" / "render.py", bin_dir / "render.py")      # 평가 코드와 같은 렌더링 (사본만 씀)
        # WSL 쪽 프로세스가 끝나도 계속 돌도록 따로 띄움 (출력은 daemon.log)
        subprocess.Popen([windows_python(), wslpath(bin_dir / "render_daemon.py"), wslpath(base), "--idle", str(IDLE_SEC)],
                         cwd=str(bin_dir), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        end = time.time() + wait
        while time.time() < end:
            if _alive(base):
                return
            time.sleep(0.5)
        raise RuntimeError(f"렌더링 담당 프로세스가 {wait}초 안에 뜨지 않음 ({base / 'daemon.log'} 확인)")


def stop_daemon(base: Path = None, wait=20) -> None:
    """담당 프로세스에 종료를 요청해 자기가 켠 한글을 닫게 함. 응답이 없으면 그 담당 프로세스만 끔.
    다른 한글 창(사용자 문서, 평가)은 건드리지 않는다 (Hwp.exe 전체를 끄지 않음)"""
    base = base or windows_temp()
    pid = _alive(base, fresh=1e9)
    if not pid:
        return
    (base / "daemon.stop").write_text("stop", encoding="utf-8")
    end = time.time() + wait
    while time.time() < end and _alive(base):
        time.sleep(0.5)
    if _alive(base):
        subprocess.run(["taskkill.exe", "/f", "/t", "/pid", str(pid)], capture_output=True)   # 담당 프로세스와 그 자식만
    (base / "daemon.alive").unlink(missing_ok=True)


def hangul_pdf(hwpx: Path, pdf: Path, timeout=180) -> dict:
    """Windows 한글로 PDF. 한글은 담당 프로세스가 한 번만 켜 두고 요청을 차례로 처리 (렌더링마다 켜면 창이 포커스를 가져감)"""
    base = windows_temp()
    try:
        ensure_daemon(base)
    except Exception as e:
        return {"ok": False, "error": str(e)}
    jobs = base / "jobs"
    jobs.mkdir(exist_ok=True)
    jid = uuid.uuid4().hex[:12]
    src, out = jobs / f"{jid}.hwpx", jobs / f"{jid}.pdf"
    req, res_f = jobs / f"{jid}.req.json", jobs / f"{jid}.res.json"
    try:
        shutil.copy(hwpx, src)
        tmp = jobs / f"{jid}.req.tmp"
        tmp.write_text(json.dumps({"hwpx": wslpath(src), "pdf": wslpath(out)}), encoding="utf-8")
        os.replace(tmp, req)                         # 다 쓴 뒤 이름을 바꿔 넣음 (담당 프로세스가 반쯤 쓴 파일을 읽지 않게)
        end = time.time() + timeout
        while time.time() < end:
            if res_f.exists():
                res = json.loads(res_f.read_text(encoding="utf-8"))
                if res.get("ok"):
                    shutil.copy(out, pdf)
                return res
            if not _alive(base, fresh=15):          # 담당 프로세스가 죽음
                return {"ok": False, "error": f"렌더링 담당 프로세스가 멈춤 ({base / 'daemon.log'} 확인)"}
            time.sleep(0.3)
        stop_daemon(base, wait=5)
        return {"ok": False, "error": f"한글 렌더링이 {timeout}초 안에 끝나지 않음 (렌더링 담당 프로세스를 정리함)"}
    finally:
        for f in (src, out, req, res_f):
            f.unlink(missing_ok=True)


def chars(pdf_path: Path) -> list:
    """(글자, 쪽, x, y, 줄 번호) — 공백 제외, 좌표 mm (글자 상자 왼쪽 아래 = 기준선 근처)"""
    out, line_id = [], 0
    with fitz.open(pdf_path) as pdf:
        for k, pg in enumerate(pdf, 1):
            for b in pg.get_text("rawdict")["blocks"]:
                for ln in b.get("lines", []):
                    line_id += 1
                    for sp in ln["spans"]:
                        for c in sp["chars"]:
                            if not c["c"].isspace():
                                out.append((c["c"], k, c["bbox"][0] * PT2MM, c["origin"][1] * PT2MM, line_id))
    return out


def overlay(input_pdf: Path, rendered_pdf: Path, work: Path) -> list:
    """쪽마다 겹쳐 그린 그림: 빨강 = 입력에만, 파랑 = 렌더링에만, 검정 = 둘 다"""
    import numpy as np
    from PIL import Image
    names = []
    for old in list(work.glob("render_diff_*.png")) + list(work.glob("render_page_*.png")):
        old.unlink()
    with fitz.open(input_pdf) as a, fitz.open(rendered_pdf) as b:
        for k in range(max(len(a), len(b))):
            def gray(doc):
                if k >= len(doc):
                    return None
                pm = doc[k].get_pixmap(dpi=DIFF_DPI, colorspace=fitz.csGRAY)
                return np.frombuffer(pm.samples, dtype=np.uint8).reshape(pm.height, pm.width)
            ga, gb = gray(a), gray(b)
            ref = ga if ga is not None else gb
            h, w = ref.shape
            white = np.full((h, w), 255, np.uint8)

            def fit(g):
                if g is None:
                    return white
                out = white.copy()
                hh, ww = min(h, g.shape[0]), min(w, g.shape[1])
                out[:hh, :ww] = g[:hh, :ww]
                return out
            ga, gb = fit(ga), fit(gb)
            img = np.stack([gb, np.minimum(ga, gb), ga], axis=-1)     # R = 렌더링, G = 둘 다, B = 입력
            Image.fromarray(img).save(work / f"render_diff_{k + 1}.png")
            if k < len(b):
                Image.fromarray(gb).save(work / f"render_page_{k + 1}.png")
            names.append(f"render_diff_{k + 1}.png")
    return names


def compare(input_pdf: Path, rendered_pdf: Path) -> dict:
    a, b = chars(input_pdf), chars(rendered_pdf)
    sm = difflib.SequenceMatcher(None, [c[0] for c in a], [c[0] for c in b], autojunk=False)
    pairs = [(a[blk.a + k], b[blk.b + k]) for blk in sm.get_matching_blocks() for k in range(blk.size)]
    with fitz.open(input_pdf) as p1, fitz.open(rendered_pdf) as p2:
        n_in, n_out = len(p1), len(p2)
    same_page = [(x, y) for x, y in pairs if x[1] == y[1]]
    dys = [y[3] - x[3] for x, y in same_page]
    dxs = [y[2] - x[2] for x, y in same_page]
    # 입력 줄마다 (쪽 차이, 세로·가로 차이 중앙값)
    by_line = {}
    for x, y in pairs:
        by_line.setdefault(x[4], []).append((x, y))
    rows = []
    for lid in sorted(by_line):
        ps = by_line[lid]
        x0 = ps[0][0]
        pg = st.median(y[1] for _, y in ps) - x0[1]
        dy = st.median(y[3] - x[3] for x, y in ps)
        dx = st.median(y[2] - x[2] for x, y in ps)
        text = "".join(x[0] for x, _ in ps)[:30]
        rows.append({"page": x0[1], "y": round(x0[3], 1), "text": text, "page_shift": pg, "dy": round(dy, 1),
                     "dx": round(dx, 1), "to_page": int(st.median(y[1] for _, y in ps))})
    # 어긋남이 시작되거나 크게 바뀌는 줄만 (같은 만큼 밀린 줄이 이어지면 첫 줄만)
    shifts, prev = [], None
    for r in rows:
        off = abs(r["dy"]) > 1.5 or abs(r["dx"]) > 1.5 or r["page_shift"] != 0
        key = (r["page_shift"], round(r["dy"] / 2), round(r["dx"] / 2))
        if off and key != prev:
            shifts.append(r)
        prev = key if off else None
    near = sum(1 for dy, dx in zip(dys, dxs) if abs(dy) <= 1 and abs(dx) <= 1)
    return {
        "pages": {"input": n_in, "rendered": n_out},
        "chars": {"input": len(a), "rendered": len(b), "matched": len(pairs), "same_page": len(same_page),
                  "within_1mm": near, "within_1mm_ratio": round(near / max(1, len(a)), 3)},
        "median_abs_dy": round(st.median(abs(v) for v in dys), 2) if dys else None,
        "median_abs_dx": round(st.median(abs(v) for v in dxs), 2) if dxs else None,
        "shifts": shifts[:20], "lines": len(rows),
        "lines_off": sum(1 for r in rows if abs(r["dy"]) > 1.5 or abs(r["dx"]) > 1.5 or r["page_shift"] != 0),
    }


def render_pdf(work: Path) -> dict:
    work = Path(work)
    if not (work / "ir.json").is_file():
        return {"ok": False, "error": "ir.json 없음"}
    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        hwpx = Path(tmp) / "pred.hwpx"
        errs = build_hwpx(work, hwpx)
        if errs:
            return {"ok": False, "error": f"HWPX로 바꿀 수 없음 ({len(errs)}개 오류) → 먼저 check_ir로 고치세요", "errors": errs[:5]}
        pdf = work / "render.pdf"
        res = hangul_pdf(hwpx, pdf)
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error", "렌더링 실패")}
    r = compare(work / "input.pdf", pdf)
    r["images"] = overlay(work / "input.pdf", pdf, work)
    r["ok"] = True
    r["seconds"] = round(time.time() - t0, 1)
    return r


def format_render(r: dict) -> str:
    if not r.get("ok"):
        return "렌더링 실패: " + r.get("error", "") + ("\n" + "\n".join(r.get("errors", [])) if r.get("errors") else "")
    c, pg = r["chars"], r["pages"]
    L = [f"[한글 렌더링] 입력 PDF {pg['input']}쪽 → 렌더링 {pg['rendered']}쪽" +
         (" (쪽 수 다름: 넘치거나 모자람)" if pg["input"] != pg["rendered"] else ""),
         f"[글자 위치] 입력 글자 {c['input']}개 중 {c['matched']}개를 렌더링에서 찾음, 같은 쪽 {c['same_page']}개, "
         f"1mm 안에 있는 글자 {c['within_1mm']}개 ({c['within_1mm_ratio']:.1%}). "
         f"같은 쪽 글자의 위치 차이 중앙값: 세로 {r['median_abs_dy']}mm, 가로 {r['median_abs_dx']}mm",
         f"[어긋난 줄] 입력 {r['lines']}줄 중 {r['lines_off']}줄이 1.5mm 넘게 어긋남. 어긋남이 시작·변하는 줄:"]
    for s in r["shifts"][:12]:
        where = f"{s['to_page']}쪽으로 넘어감, " if s["page_shift"] else ""
        L.append(f"  - 입력 {s['page']}쪽 y={s['y']}mm \"{s['text']}\": {where}세로 {s['dy']:+}mm, 가로 {s['dx']:+}mm")
    if not r["shifts"]:
        L.append("  - 없음")
    L.append(f"[그림] {', '.join(r['images'])} : 빨강 = 입력에만 있음, 파랑 = 렌더링에만 있음, 검정 = 겹침. "
             "read로 보고 위치·크기·줄 간격을 고친다")
    L.append("(평가와 같은 한글 렌더링. 세로가 계속 +로 밀리면 줄 간격·문단 간격·글자 크기·여백을, 쪽 수가 늘면 넘침을 의심)")
    return "\n".join(L)


if __name__ == "__main__":
    if sys.argv[1:] == ["--stop"]:
        stop_daemon()
        print("담당 프로세스와 한글을 껐음")
    else:
        print(format_render(render_pdf(Path(sys.argv[1]))))
