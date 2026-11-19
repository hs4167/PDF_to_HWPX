"""HWPX 파일을 압축 푼 폴더 형태로 풉니다. (pack_hwpx.py의 반대)

사용법:
    python unpack_hwpx.py <HWPX 파일> <만들 폴더>
    python unpack_hwpx.py Test_A.hwpx Test_A

    이미 내용이 있는 폴더에 덮어쓰려면 --force
    python unpack_hwpx.py Test_A.hwpx Test_A --force
"""
import argparse
import sys
import zipfile
from pathlib import Path


def unpack(src: Path, folder: Path) -> int:
    root = folder.resolve()
    count = 0
    with zipfile.ZipFile(src) as z:
        for info in z.infolist():
            target = (folder / info.filename).resolve()
            # 압축 파일 안의 경로가 폴더 밖으로 나가지 않도록 막음
            if root != target and root not in target.parents:
                sys.exit(f"오류: 폴더 밖을 가리키는 경로가 있습니다: {info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(info))
            count += 1
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description="HWPX 파일을 압축 푼 폴더로 만들기")
    parser.add_argument("file", help="풀 HWPX 파일 (예: Test_A.hwpx)")
    parser.add_argument("folder", help="만들 폴더 이름 (예: Test_A)")
    parser.add_argument("--force", action="store_true", help="이미 내용이 있는 폴더에 덮어쓰기")
    args = parser.parse_args()

    src = Path(args.file)
    folder = Path(args.folder)

    if not src.is_file():
        sys.exit(f"오류: 파일을 찾을 수 없습니다: {src}")
    if not zipfile.is_zipfile(src):
        sys.exit(f"오류: ZIP 형식이 아닙니다 (HWPX가 아니거나 .hwp 바이너리일 수 있음): {src}")

    with zipfile.ZipFile(src) as z:
        names = z.namelist()
        if "mimetype" not in names:
            print("알림: mimetype 파일이 없습니다. 정상적인 HWPX가 아닐 수 있습니다.")
        elif names[0] != "mimetype":
            print("알림: mimetype이 맨 앞에 있지 않습니다. 한글에서 열리지 않을 수 있습니다.")

    if folder.exists() and any(folder.iterdir()) and not args.force:
        sys.exit(f"오류: {folder} 폴더에 이미 파일이 있습니다. 덮어쓰려면 --force를 붙이세요.")

    folder.mkdir(parents=True, exist_ok=True)
    count = unpack(src, folder)
    print(f"완료: {src} → {folder} (파일 {count}개)")


if __name__ == "__main__":
    main()