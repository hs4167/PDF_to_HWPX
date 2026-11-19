"""압축을 푼 HWPX 폴더를 다시 .hwpx 파일로 묶습니다.

사용법:
    python pack_hwpx.py <대상 폴더> <생성할 파일명>
    python pack_hwpx.py Test_Add_Line Test_A.hwpx
"""
import argparse
import sys
import zipfile
from pathlib import Path


def pack(folder: Path, out: Path) -> None:
    with zipfile.ZipFile(out, "w") as z:
        # 1) mimetype을 맨 앞에, 압축 없이
        z.write(folder / "mimetype", "mimetype", compress_type=zipfile.ZIP_STORED)

        # 2) 나머지 파일은 폴더 이름 없이, 압축해서
        for p in sorted(folder.rglob("*")):
            if p.is_file() and p.name != "mimetype":
                z.write(p, p.relative_to(folder).as_posix(),
                        compress_type=zipfile.ZIP_DEFLATED)


def main() -> None:
    parser = argparse.ArgumentParser(description="압축 푼 HWPX 폴더를 .hwpx로 다시 묶기")
    parser.add_argument("folder", help="압축을 푼 폴더 (안에 mimetype, Contents/ 가 있어야 함)")
    parser.add_argument("output", help="생성할 파일명 (예: Test_A.hwpx)")
    args = parser.parse_args()

    folder = Path(args.folder)
    out = Path(args.output)

    if not folder.is_dir():
        sys.exit(f"오류: 폴더를 찾을 수 없습니다: {folder}")

    if not (folder / "mimetype").is_file():
        # 흔한 실수: 폴더를 한 겹 더 감싸서 지정한 경우
        nested = [d for d in folder.iterdir() if d.is_dir() and (d / "mimetype").is_file()]
        hint = f"\n  혹시 이 폴더를 지정하려던 것인가요? {nested[0]}" if nested else ""
        sys.exit(f"오류: {folder} 안에 mimetype 파일이 없습니다.{hint}")

    if out.suffix.lower() != ".hwpx":
        print(f"알림: 파일 확장자가 .hwpx가 아닙니다 ({out.name})")

    out.parent.mkdir(parents=True, exist_ok=True)
    pack(folder, out)
    print(f"완료: {out}")


if __name__ == "__main__":
    main()