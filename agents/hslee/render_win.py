"""Windows 쪽에서 도는 렌더링 스크립트 (render.py가 Windows 임시 폴더로 복사해 Windows 파이썬으로 실행)

    python.exe render_win.py 입력.hwpx 출력.pdf

평가 코드와 같은 방식(eval/render.py의 Hangul.to_pdf: 한글 → 다른 이름으로 저장 → PDF)으로 PDF를 만든다.
render.py(평가 코드 사본)가 같은 폴더에 있어야 한다. 결과는 stdout에 JSON 한 줄.
"""
import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main():
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    hwp = None
    try:
        from render import Hangul
        hwp = Hangul(show=False, timeout=60, retries=1)
        pages = hwp.to_pdf(src, dst)
        print(json.dumps({"ok": True, "pages": pages}))
    except Exception as e:
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-800:]}))
    finally:
        if hwp is not None:
            hwp.quit()


if __name__ == "__main__":
    main()
