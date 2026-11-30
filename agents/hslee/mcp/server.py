"""MCP 서버 (FastMCP, stdio): 모델이 쓰는 도구. 하네스(harness/agent.ts)가 문서마다 띄운다

    python agents/hslee/mcp/server.py --workdir 작업폴더

도구 이름은 pi에서 mcp__hwpx__<도구>로 보인다.

안전 원칙 (서버는 pi 가드 밖에서 돌므로 서버 코드에서 지킴)
    - 경로를 인자로 받지 않는다. 작업 폴더는 시작할 때 고정
    - 작업 폴더 밖 파일은 읽지 않고, 작업 폴더도 바꾸지 않는다 (검사는 임시 폴더에서)
    - 돌려주는 내용에 작업 폴더 밖 정보(임시 경로, 저장소 경로)를 넣지 않는다
"""
import argparse
import sys
from pathlib import Path

from fastmcp import FastMCP

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import pipeline  # noqa: E402

MAX_ERRORS = 50

ap = argparse.ArgumentParser()
ap.add_argument("--workdir", required=True)
WORK = Path(ap.parse_args().workdir).resolve()

mcp = FastMCP(
    "hwpx",
    instructions="중간 산출물 JSON(ir.json)을 HWPX로 바꿀 수 있는지 검사하는 도구",
)


@mcp.tool
def check_ir(path: str = "ir.json") -> str:
    """작업 폴더의 ir.json을 최종 변환과 같은 방법(그림 crop 잘라내기 → JSON 스키마·스타일 참조 검사 → HWPX 만들기)으로
    변환해 보고 결과를 알려 준다. path는 생략해도 되고, 주더라도 항상 작업 폴더의 ir.json을 검사한다.
    오류는 '줄 번호 · JSON 안 경로: 이유' 형식이고, 모두 고쳐 통과해야 HWPX가 만들어진다.
    고칠 때는 ir.json 전체를 다시 쓰지 말고 edit 도구로 그 부분만 바꾼다."""
    # 모델이 준 path는 열지 않는다 (서버는 가드 밖이므로). 이름만 확인해 착각을 알려 줌
    if Path(path).name != "ir.json":
        return f"check_ir는 작업 폴더의 ir.json만 검사합니다 (받은 path: {Path(path).name}). 결과를 ir.json으로 쓰고 다시 부르세요."
    r = pipeline.check(WORK)
    if r["ok"]:
        return f"통과: ir.json을 HWPX로 변환할 수 있음 (그림 {r.get('crops', 0)}개 잘라 넣음)"
    errs = r["errors"]
    shown = [e if len(e) <= 400 else e[:400] + " …" for e in errs[:MAX_ERRORS]]
    more = f"\n… 외 {len(errs) - MAX_ERRORS}개" if len(errs) > MAX_ERRORS else ""
    return (f"오류 {len(errs)}개. ir.json 전체를 다시 쓰지 말고, 알려 준 줄 근처만 read로 보고 edit로 그 부분만 고친 뒤 "
            f"다시 check_ir:\n" + "\n".join(f"- {e}" for e in shown) + more)


if __name__ == "__main__":
    mcp.run(show_banner=False)
