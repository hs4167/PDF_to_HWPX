"""들여쓰기한 XML을 한글 원본처럼 한 줄로 되돌린다 (파일을 직접 고침).
hwpx로 다시 압축하기 전에 실행한다.

대상: 각 폴더의 Contents/header.xml, Contents/section*.xml

사용법 (압축 푼 폴더들이 있는 곳에서, 스크립트는 tools/에 있음):
    python ..\\tools\\xml_minify.py                      ← Contents가 있는 모든 폴더
    python ..\\tools\\xml_minify.py baseline             ← baseline 폴더만
    python ..\\tools\\xml_minify.py --keep-comments      ← 주석을 지우지 않음

한글 저장 형식과 똑같이 맞춘다:
    - 선언문 바로 뒤에 루트 태그가 이어짐 (줄바꿈 없음)
    - 태그 사이 공백·줄바꿈 없음, 파일 끝 줄바꿈 없음
    - 주석(<!-- -->)은 기본으로 제거

안전장치: 공백(과 주석)을 뺀 내용이 원래와 하나라도 다르면 저장하지 않는다.
"""
from xml_common import (canonical, dump, find_targets, load, make_parser,
                        read_declaration, run_all, short, strip_layout)


def remove_comments(root):
    for c in root.xpath("//comment()"):
        parent = c.getparent()
        if c.tail:  # 주석 뒤에 붙은 글자는 살림
            prev = c.getprevious()
            if prev is not None:
                prev.tail = (prev.tail or "") + c.tail
            else:
                parent.text = (parent.text or "") + c.tail
        parent.remove(c)


def minify(path, keep_comments):
    decl = read_declaration(path)
    root = load(path)
    if not keep_comments:
        remove_comments(root)
    before = canonical(root)

    strip_layout(root)

    if canonical(root) != before:
        print(f"[실패] {short(path)}: 내용이 달라져서 저장하지 않았습니다.")
        return False
    dump(root, decl, path, newline_after_decl=False)
    print(f"[완료] {short(path)}")
    return True


def main():
    p = make_parser("hwpx XML 한 줄로 되돌리기 (Contents 안의 파일을 직접 고침)")
    p.add_argument("--keep-comments", action="store_true", help="주석을 지우지 않음")
    a = p.parse_args()
    run_all(find_targets(a.folders), minify, keep_comments=a.keep_comments)


if __name__ == "__main__":
    main()
