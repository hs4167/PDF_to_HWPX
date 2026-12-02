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
    instructions="중간 산출물 JSON(ir.json)을 검사하는 도구: check_ir(HWPX로 바꿀 수 있는지), compare_pdf(입력 PDF와 내용·크기 비교)",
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
        msg = f"통과: ir.json을 HWPX로 변환할 수 있음 (그림 {r.get('crops', 0)}개 잘라 넣음)"
        todo = pipeline.todo_equations(WORK)
        if todo:
            msg += (f"\n단, 수식 자리 {len(todo)}개가 아직 TODO로 남아 있음 (줄 번호: "
                    + ", ".join(f"{n}({line})" for n, line in todo[:20]) + (" …" if len(todo) > 20 else "")
                    + "). eq_sheet_k.jpg의 같은 번호 그림을 보고 한글 수식 스크립트로 바꾸세요.")
        return msg
    errs = r["errors"]
    shown = [e if len(e) <= 400 else e[:400] + " …" for e in errs[:MAX_ERRORS]]
    more = f"\n… 외 {len(errs) - MAX_ERRORS}개" if len(errs) > MAX_ERRORS else ""
    return (f"오류 {len(errs)}개. ir.json 전체를 다시 쓰지 말고, 알려 준 줄 근처만 read로 보고 edit로 그 부분만 고친 뒤 "
            f"다시 check_ir:\n" + "\n".join(f"- {e}" for e in shown) + more)


@mcp.tool
def compare_pdf(path: str = "ir.json") -> str:
    """작업 폴더의 ir.json을 입력 PDF에서 읽은 값(page_k.json)과 직접 비교한다 (렌더링 없음, 정답 사용 안 함).
    빠진 글자·남는 글자(ir.json 줄 번호), charStyle의 글자 크기·색이 PDF와 다른 것, PDF 영문 글꼴 이름을 그대로 쓴 것,
    수식 개수·크기 누락, 쪽 크기·여백, 그림·선 개수와 선 위치를 알려 준다. 줄 나눔·쪽 넘침은 알 수 없다.
    check_ir가 통과한 뒤 부르고, 알려 준 곳을 edit로 고친다."""
    if Path(path).name != "ir.json":
        return f"compare_pdf는 작업 폴더의 ir.json만 비교합니다 (받은 path: {Path(path).name})."
    return pipeline.format_compare(pipeline.compare_pdf(WORK))


MAX_RENDER = 8                 # 한글 렌더링은 무거우므로 문서(서버 프로세스)마다 횟수 제한
_renders = 0


@mcp.tool
def render_pdf(path: str = "ir.json") -> str:
    """작업 폴더의 ir.json을 HWPX로 바꿔 한글(평가와 같은 렌더링)로 PDF를 만들고 입력 PDF와 비교한다 (정답 사용 안 함).
    쪽 수, 글자 위치 차이(어긋나기 시작하는 줄과 mm), 겹쳐 그린 그림 render_diff_k.png(빨강 = 입력에만, 파랑 = 렌더링에만)를
    알려 준다. check_ir가 통과한 뒤 부르고, 그림은 read로 본다. 문서마다 최대 8번."""
    global _renders
    if Path(path).name != "ir.json":
        return f"render_pdf는 작업 폴더의 ir.json만 렌더링합니다 (받은 path: {Path(path).name})."
    if _renders >= MAX_RENDER:
        return f"render_pdf는 문서마다 {MAX_RENDER}번까지만 쓸 수 있습니다. 지금 결과로 마무리하세요."
    _renders += 1
    import render
    r = render.format_render(render.render_pdf(WORK))
    return f"(render_pdf {_renders}/{MAX_RENDER}번째)\n" + r


if __name__ == "__main__":
    mcp.run(show_banner=False)
