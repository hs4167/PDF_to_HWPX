"""압축 푼 HWPX 폴더의 XML을 읽기 좋게 들여쓰기한다 (파일을 직접 고침).
다 고친 뒤에는 xml_minify.py로 한 줄로 되돌리고 pack_hwpx.py로 묶는다.

대상: 각 폴더의 Contents/header.xml, Contents/section*.xml

사용법 (압축 푼 폴더들이 있는 곳에서, 스크립트는 tools/에 있음):
    python ..\\tools\\xml_pretty.py                      ← Contents가 있는 모든 폴더
    python ..\\tools\\xml_pretty.py baseline             ← baseline 폴더만
    python ..\\tools\\xml_pretty.py baseline text_box_and_line
    python ..\\tools\\xml_pretty.py --space 4            ← 4칸 들여쓰기

안전장치: 공백을 뺀 내용이 원래와 하나라도 다르면 저장하지 않는다.
"""
from xml_common import (add_indent, canonical, dump, find_targets, load,
                        make_parser, read_declaration, run_all, short, strip_layout)


def pretty(path, space):
    decl = read_declaration(path)
    root = load(path)
    before = canonical(root)

    strip_layout(root)          # 기존 불규칙한 줄바꿈 제거
    add_indent(root, space)     # 깊이마다 들여쓰기

    if canonical(root) != before:
        print(f"[실패] {short(path)}: 내용이 달라져서 저장하지 않았습니다.")
        return False
    dump(root, decl, path, newline_after_decl=True)
    print(f"[완료] {short(path)}")
    return True


def main():
    p = make_parser("hwpx XML 들여쓰기 (Contents 안의 파일을 직접 고침)")
    p.add_argument("--space", type=int, default=2, help="들여쓰기 칸 수 (기본 2)")
    a = p.parse_args()
    run_all(find_targets(a.folders), pretty, space=" " * a.space)


if __name__ == "__main__":
    main()
