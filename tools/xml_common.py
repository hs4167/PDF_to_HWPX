"""hwpx XML 정리/되돌리기 공통 함수.

- 글자 내용(hp:t)과 그 안의 공백은 절대 건드리지 않는다.
- 태그 사이의 '공백만 있는' 부분만 추가하거나 제거한다.
"""
import argparse
import glob
import os
import sys

from lxml import etree

# 명령을 실행한 폴더 기준으로 찾는다 (압축 푼 HWPX 폴더들이 있는 곳에서 실행)
BASE_DIR = os.getcwd()

# 글자를 담는 요소: 이 안의 공백은 실제 내용이므로 손대지 않는다
TEXT_TAGS = {"t"}


# ---------------------------------------------------------------------------
# 대상 파일 찾기
# ---------------------------------------------------------------------------
def find_targets(names):
    """처리할 XML 파일 목록을 돌려준다.

    names가 비어 있으면 지금 폴더 아래에서 Contents 폴더가 있는 하위 폴더를 모두 찾는다.
    names에 폴더 이름(예: baseline)을 주면 그 폴더만 처리한다.
    각 폴더의 Contents/header.xml 과 Contents/section*.xml 이 대상이다.
    """
    if names:
        folders = [n if os.path.isabs(n) else os.path.join(BASE_DIR, n) for n in names]
    else:
        folders = sorted(
            os.path.join(BASE_DIR, d)
            for d in os.listdir(BASE_DIR)
            if os.path.isdir(os.path.join(BASE_DIR, d, "Contents"))
        )

    targets = []
    for folder in folders:
        contents = os.path.join(folder, "Contents")
        if not os.path.isdir(contents):
            print(f"[건너뜀] {os.path.basename(folder)}: Contents 폴더가 없습니다.")
            continue
        files = []
        header = os.path.join(contents, "header.xml")
        if os.path.isfile(header):
            files.append(header)
        files += sorted(glob.glob(os.path.join(contents, "section*.xml")))
        if not files:
            print(f"[건너뜀] {os.path.basename(folder)}: header.xml, section*.xml 이 없습니다.")
        targets += files
    return targets


def short(path):
    """화면 출력용: 지금 폴더 기준 상대 경로"""
    return os.path.relpath(path, BASE_DIR)


def make_parser(description):
    p = argparse.ArgumentParser(description=description)
    p.add_argument(
        "folders",
        nargs="*",
        help="처리할 폴더 이름 (예: baseline). 생략하면 Contents가 있는 모든 폴더",
    )
    return p


def run_all(targets, func, **kwargs):
    if not targets:
        sys.exit("처리할 파일이 없습니다.")
    ok = True
    for path in targets:
        ok &= func(path, **kwargs)
    print("-" * 40)
    print("모두 완료" if ok else "일부 파일 실패 (위 [실패] 확인)")
    sys.exit(0 if ok else 1)


# ---------------------------------------------------------------------------
# XML 처리
# ---------------------------------------------------------------------------
def local_name(el):
    """'{네임스페이스}t' → 't'"""
    tag = el.tag
    if not isinstance(tag, str):  # 주석, 처리 명령 등
        return ""
    return tag.rsplit("}", 1)[-1]


def read_declaration(path):
    """원본 첫 줄의 <?xml ... ?> 선언을 그대로 가져온다 (standalone 등 유지)."""
    with open(path, "rb") as f:
        head = f.read(300).decode("utf-8", errors="ignore").lstrip("﻿")
    if head.startswith("<?xml"):
        return head[: head.index("?>") + 2]
    return '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'


def load(path):
    """공백을 그대로 보존한 채 XML을 읽는다."""
    parser = etree.XMLParser(remove_blank_text=False, strip_cdata=False)
    return etree.parse(path, parser).getroot()


def _blank(s):
    return s is None or s.strip() == ""


def strip_layout(el):
    """태그 사이의 공백만 있는 부분을 제거한다 (hp:t 안은 제외)."""
    if local_name(el) in TEXT_TAGS:
        return
    children = list(el)
    if children:
        if _blank(el.text):
            el.text = None
        for c in children:
            if _blank(c.tail):
                c.tail = None
            strip_layout(c)


def add_indent(el, space="  ", level=0):
    """깊이마다 space만큼 들여쓴다 (hp:t 안은 제외)."""
    if local_name(el) in TEXT_TAGS:
        return
    children = list(el)
    if not children:
        return
    inner = "\n" + space * (level + 1)
    if _blank(el.text):
        el.text = inner
    for i, c in enumerate(children):
        add_indent(c, space, level + 1)
        last = i == len(children) - 1
        if _blank(c.tail):
            c.tail = "\n" + space * level if last else inner


def canonical(root):
    """비교용: 레이아웃 공백을 뺀 표준 형식(C14N) 바이트."""
    clone = etree.fromstring(etree.tostring(root))
    strip_layout(clone)
    try:
        return etree.tostring(clone, method="c14n")
    except etree.C14NError:  # 표준 형식 변환이 안 되는 특이한 파일이면 일반 비교
        return etree.tostring(clone, encoding="utf-8")


def dump(root, decl, path, newline_after_decl):
    body = etree.tostring(root, encoding="unicode")
    sep = "\n" if newline_after_decl else ""
    text = decl + sep + body + ("\n" if newline_after_decl else "")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
