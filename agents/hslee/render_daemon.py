"""Windows 쪽 렌더링 담당 프로세스: 한글을 한 번만 숨김 상태로 켜 두고 요청을 차례로 PDF로 만든다

    python.exe render_daemon.py 작업폴더 [--idle 600]

render.py(WSL)가 띄우고 요청을 넣는다. 렌더링할 때마다 한글을 새로 켜면 창이 잠깐 만들어지며 포커스를 가져가
전체 화면 프로그램이 내려가므로, 한 번 켠 한글을 계속 쓴다. 평가 코드와 같은 렌더링(eval/render.py 사본의 Hangul.to_pdf).

작업폴더 (Windows 임시 폴더 아래, render.py가 정함)
    daemon.alive          1초마다 갱신하는 표시 파일 (pid, 시각). render.py가 살아 있는지 확인
    jobs/{id}.req.json    요청 {"hwpx": ..., "pdf": ...} (render.py가 다 쓴 뒤 이름을 바꿔 넣음)
    jobs/{id}.res.json    결과 {"ok": true, "pages": n} 또는 {"ok": false, "error": ...}
    daemon.stop           있으면 한글을 닫고 끝냄 (render.py stop_daemon)
    daemon.log            기록
요청이 --idle초 동안 없으면 한글을 끄고 끝낸다.
다른 한글 창(사용자가 편집 중인 문서, 평가)은 건드리지 않는다: 평가 코드의 restart()는 모든 Hwp.exe를 강제 종료하므로
쓰지 않고(retries=0), 멈추면 자기가 켠 한글만 닫고 새로 켠다.
"""
import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--idle", type=int, default=1800)
    a = ap.parse_args()
    base = Path(a.base)
    jobs = base / "jobs"
    jobs.mkdir(parents=True, exist_ok=True)
    alive = base / "daemon.alive"
    log = open(base / "daemon.log", "a", encoding="utf-8")

    def say(msg):
        log.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
        log.flush()

    def beat():
        tmp = base / "daemon.alive.tmp"
        tmp.write_text(json.dumps({"pid": os.getpid(), "time": time.time()}), encoding="utf-8")
        os.replace(tmp, alive)

    from render import Hangul
    beat()
    hwp = Hangul(show=False, timeout=60, retries=0)
    say(f"한글 켬 (pid {os.getpid()})")
    last = time.time()
    try:
        stop = base / "daemon.stop"
        stop.unlink(missing_ok=True)
        while time.time() - last < a.idle:
            beat()
            if stop.exists():
                stop.unlink(missing_ok=True)
                say("종료 요청 → 종료")
                break
            reqs = sorted(jobs.glob("*.req.json"), key=lambda p: p.stat().st_mtime)
            if not reqs:
                time.sleep(0.5)
                continue
            req = reqs[0]
            jid = req.name[: -len(".req.json")]
            try:
                r = json.loads(req.read_text(encoding="utf-8"))
                t0 = time.time()
                try:
                    pages = hwp.to_pdf(Path(r["hwpx"]), Path(r["pdf"]))
                except Exception as e:                       # 자기가 켠 한글만 닫고 새로 켜서 한 번 더
                    say(f"{jid} 실패 → 한글 다시 켬: {e}")
                    hwp.quit()
                    hwp = Hangul(show=False, timeout=60, retries=0)
                    pages = hwp.to_pdf(Path(r["hwpx"]), Path(r["pdf"]))
                res = {"ok": True, "pages": pages, "seconds": round(time.time() - t0, 1)}
            except Exception as e:
                res = {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-600:]}
            tmp = jobs / f"{jid}.res.tmp"
            tmp.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, jobs / f"{jid}.res.json")
            req.unlink(missing_ok=True)
            say(f"{jid} {'ok' if res.get('ok') else res.get('error')}")
            last = time.time()
        else:
            say(f"{a.idle}초 동안 요청 없음 → 종료")
    finally:
        # 한글 닫기(COM Quit)가 멈추는 일이 있어 20초만 기다리고 프로세스를 끝냄 (멈춘 채 남아 있던 일 2026-12-01)
        import threading
        t = threading.Thread(target=hwp.quit, daemon=True)
        t.start()
        t.join(20)
        if t.is_alive():
            say("한글 닫기가 20초 안에 끝나지 않음 → 강제 종료")
        alive.unlink(missing_ok=True)
        log.close()
        os._exit(0)


if __name__ == "__main__":
    main()
