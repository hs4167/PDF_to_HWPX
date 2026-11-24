"""HWPX → 평가 요소 목록

사용법:
    python hwpx_parse.py test_metrics.hwpx              # 요소 표 출력
    python hwpx_parse.py test_metrics.hwpx --json out.json

요소 (Element):
    eid        요소 번호 (문서 순서, E0, E1, ...)
    kind       paragraph | equation | textbox | rect | ellipse | line | picture | table | cell
               | header | footer | footnote | endnote
    parent     담고 있는 그릇의 eid (본문 최상위면 None)
    section    구역 번호 (section0.xml → 0)
    path       XML 안 위치 (자식 순번 목록, 색 칠하기에서 다시 찾을 때 사용)
    text       글자 (문단만. 줄바꿈 \n, 탭 \t)
    runs       [(글자, charPr id), ...] (문단만, 글자 단위 강조 계산용)
    para_pr    문단 모양 id, style 스타일 id (문단만)
    script     수식 스크립트 (수식만)
    geom       위치·크기 정보 (개체만, HWPUNIT)

규칙:
    - 글자도 개체도 없는 빈 문단은 요소에서 뺀다 (렌더링되지 않아 구역이 없음)
    - 개체만 붙어 있고 글자가 없는 문단도 문단 요소로는 빼고, 개체만 요소로 남긴다
    - 표·그림·도형의 캡션(hp:caption) 안 문단은 그 개체를 parent로 하는 문단 요소 (2026-11-23)
    - 고정폭 빈칸(hp:fwSpace)은 빈칸 한 칸으로 읽는다 (2026-11-23)
    - 자동 번호(hp:autoNum, 캡션·각주 번호)는 보이는 번호 글자로 읽는다. 쪽 번호는 제외 (2026-11-23)
"""
import argparse
import json
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, asdict
from typing import Optional

NS = {
    "hp": "http://www.hancom.co.kr/hwpml/2011/paragraph",
    "hs": "http://www.hancom.co.kr/hwpml/2011/section",
    "hh": "http://www.hancom.co.kr/hwpml/2011/head",
    "hc": "http://www.hancom.co.kr/hwpml/2011/core",
}
HP = "{%s}" % NS["hp"]
HH = "{%s}" % NS["hh"]

# 요소로 잡을 개체 태그 → kind
OBJECT_KINDS = {
    "equation": "equation",
    "rect": "rect",          # 글자가 들어 있으면 textbox로 바꿔 부름
    "ellipse": "ellipse",
    "line": "line",
    "pic": "picture",
    "tbl": "table",
    "tc": "cell",
    "header": "header",
    "footer": "footer",
    "footNote": "footnote",
    "endNote": "endnote",
}
# 안에 문단을 담는 그릇 (이 아래 문단의 parent가 됨)
CONTAINERS = {"rect", "ellipse", "tc", "header", "footer", "footNote", "endNote"}


def local(tag) -> str:
    if not isinstance(tag, str):      # lxml의 주석·처리 명령 노드
        return ""
    return tag.split("}", 1)[1] if "}" in tag else tag


@dataclass
class Element:
    eid: str
    kind: str
    parent: Optional[str]
    section: int
    path: list
    text: str = ""
    runs: list = field(default_factory=list)
    para_pr: Optional[str] = None
    style: Optional[str] = None
    script: Optional[str] = None
    geom: dict = field(default_factory=dict)


# ------------------------------------------------------------------ 문단

def paragraph_runs(p: ET.Element):
    """문단의 직속 run들에서 (글자, charPr) 목록과 문단 안 개체 목록을 뽑는다."""
    runs, objects = [], []
    for ci, run in enumerate(p):
        if local(run.tag) != "run":
            continue
        cp = run.get("charPrIDRef")
        for ri, child in enumerate(run):
            name = local(child.tag)
            if name == "t":
                buf = child.text or ""
                for sub in child:
                    sname = local(sub.tag)
                    if sname == "lineBreak":
                        buf += "\n"
                    elif sname == "tab":
                        buf += "\t"
                    elif sname == "fwSpace":
                        buf += " "
                    buf += sub.tail or ""
                if buf:
                    runs.append((buf, cp))
            elif name == "ctrl":
                num = auto_number_text(child)
                if num:
                    runs.append((num, cp))
            elif name in OBJECT_KINDS:
                objects.append(([ci, ri], child))
    return runs, objects


def auto_number_text(ctrl: ET.Element) -> str:
    """캡션·각주의 자동 번호(hp:autoNum)를 화면에 보이는 글자로 ("표 1"의 1, 각주 "1)").
    쪽 번호(numType=PAGE)는 쪽마다 달라 XML 값으로 알 수 없으므로 뺀다."""
    for an in ctrl:
        if local(an.tag) != "autoNum" or an.get("numType") == "PAGE":
            continue
        fmt = an.find(HP + "autoNumFormat")
        pre = fmt.get("prefixChar", "") if fmt is not None else ""
        suf = fmt.get("suffixChar", "") if fmt is not None else ""
        return f"{pre}{an.get('num', '')}{suf}"
    return ""


def geometry(obj: ET.Element) -> dict:
    g = {}
    sz = obj.find(HP + "sz")
    if sz is not None:
        g["w"], g["h"] = int(sz.get("width", 0)), int(sz.get("height", 0))
    pos = obj.find(HP + "pos")
    if pos is not None:
        g.update(treat_as_char=pos.get("treatAsChar") == "1",
                 vert_rel=pos.get("vertRelTo"), horz_rel=pos.get("horzRelTo"),
                 vert_off=int(pos.get("vertOffset", 0)), horz_off=int(pos.get("horzOffset", 0)))
    for name in ("startPt", "endPt"):
        pt = obj.find("{%s}%s" % (NS["hc"], name))
        if pt is not None:
            g[name] = (int(pt.get("x")), int(pt.get("y")))
    if local(obj.tag) == "tc":
        addr, span = obj.find(HP + "cellAddr"), obj.find(HP + "cellSpan")
        if addr is not None:
            g["row"], g["col"] = int(addr.get("rowAddr")), int(addr.get("colAddr"))
        if span is not None:
            g["row_span"], g["col_span"] = int(span.get("rowSpan")), int(span.get("colSpan"))
    return g


# ------------------------------------------------------------------ 순회

class Parser:
    def __init__(self):
        self.elements = []
        self.nodes = {}     # eid → XML 노드 (색 칠하기에서 직접 고칠 때 사용)

    def new(self, node=None, **kw) -> Element:
        e = Element(eid=f"E{len(self.elements)}", **kw)
        self.elements.append(e)
        self.nodes[e.eid] = node
        return e

    def walk(self, node: ET.Element, path: list, parent: Optional[str], section: int):
        """node 아래를 문서 순서로 훑는다."""
        for i, child in enumerate(node):
            name = local(child.tag)
            cpath = path + [i]
            if name == "p":
                self.paragraph(child, cpath, parent, section)
            elif name in OBJECT_KINDS:
                self.obj(child, cpath, parent, section)
            else:
                self.walk(child, cpath, parent, section)

    def paragraph(self, p, path, parent, section):
        runs, _ = paragraph_runs(p)
        text = "".join(t for t, _ in runs)
        if text.strip():
            e = self.new(node=p, kind="paragraph", parent=parent, section=section, path=path,
                         text=text, runs=runs, para_pr=p.get("paraPrIDRef"),
                         style=p.get("styleIDRef"))
            owner = e.eid
        else:
            owner = parent              # 빈 문단은 요소로 만들지 않음
        # 문단 안 개체와 ctrl(머리말·꼬리말 등)을 XML에 나온 순서 그대로 훑는다
        # (한글 HeadCtrl 순서 = XML 순서이므로, 수식 VisualString을 순서로 붙일 수 있음)
        for i, child in enumerate(p):
            if local(child.tag) != "run":
                continue
            for j, rc in enumerate(child):
                name = local(rc.tag)
                if name in OBJECT_KINDS:
                    self.obj(rc, path + [i, j], owner, section)
                elif name == "ctrl":
                    self.walk(rc, path + [i, j], owner, section)

    def obj(self, o, path, parent, section):
        name = local(o.tag)
        kind = OBJECT_KINDS[name]
        has_text = o.find(HP + "drawText") is not None
        if name == "rect" and has_text:
            kind = "textbox"
        e = self.new(node=o, kind=kind, parent=parent, section=section, path=path, geom=geometry(o))
        # 캡션: 개체 안 hp:caption의 문단 → 이 개체가 parent (표는 tr보다 앞, 그림·도형은 맨 끝에 있음)
        for i, c in enumerate(o):
            if local(c.tag) == "caption":
                self.walk(c, path + [i], e.eid, section)
        if name == "equation":
            sc = o.find(HP + "script")
            e.script = (sc.text or "") if sc is not None else ""
            return
        if name == "tbl":
            # 표 → 행(tr) → 칸(tc)
            for i, tr in enumerate(o):
                if local(tr.tag) == "tr":
                    for j, tc in enumerate(tr):
                        if local(tc.tag) == "tc":
                            self.obj(tc, path + [i, j], e.eid, section)
            return
        if name in CONTAINERS:
            self.walk(o, path, e.eid, section)


def section_names(z: zipfile.ZipFile):
    names = [n for n in z.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n)]
    return sorted(names, key=lambda n: int(re.search(r"\d+", n.split("/")[-1]).group()))


def parse_roots(roots) -> Parser:
    """이미 읽은 section 루트들(ElementTree 또는 lxml)을 순회. 노드 참조가 필요할 때 사용"""
    pr = Parser()
    for si, root in enumerate(roots):
        pr.walk(root, [], None, si)
    return pr


def parse_hwpx(path) -> list:
    with zipfile.ZipFile(path) as z:
        roots = [ET.fromstring(z.read(n)) for n in section_names(z)]
    return parse_roots(roots).elements


# ------------------------------------------------------------------ 모양 정의 (M4용)

def _attrs(e: ET.Element, skip=("id",)):
    return {k: v for k, v in sorted(e.attrib.items()) if k not in skip}


def _canon(e: ET.Element):
    """정의를 id 없이 비교 가능한 형태로 (태그, 속성, 자식들)"""
    return [local(e.tag), _attrs(e), [_canon(c) for c in e]]


def load_styles(path) -> dict:
    """header.xml의 글자·문단 모양과 글꼴 이름. 반환: {'char': {id: 정의}, 'para': {...}}"""
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("Contents/header.xml"))
    fonts = {}
    for ff in root.iter(HH + "fontface"):
        lang = ff.get("lang")
        for f in ff.iter(HH + "font"):
            fonts[(lang, f.get("id"))] = f.get("face")

    char = {}
    for cp in root.iter(HH + "charPr"):
        d = _canon(cp)
        ref = cp.find(HH + "fontRef")
        if ref is not None:   # 글꼴 번호 대신 글꼴 이름으로 (문서마다 번호가 다를 수 있음)
            names = {k: fonts.get((k.upper(), v), v) for k, v in ref.attrib.items()}
            d[2] = [c if c[0] != "fontRef" else ["fontRef", names, []] for c in d[2]]
        char[cp.get("id")] = d
    para = {pp.get("id"): _canon(pp) for pp in root.iter(HH + "paraPr")}
    return {"char": char, "para": para}


# ------------------------------------------------------------------ 실행

def main():
    ap = argparse.ArgumentParser(description="HWPX → 평가 요소 목록")
    ap.add_argument("src")
    ap.add_argument("--json", help="요소 목록을 JSON으로 저장")
    args = ap.parse_args()

    els = parse_hwpx(args.src)
    print(f"요소 {len(els)}개\n")
    print(f"{'eid':5} {'kind':10} {'parent':7} 내용")
    for e in els:
        if e.kind == "paragraph":
            info = f"para={e.para_pr} char={[c for _, c in e.runs]} {e.text[:30]!r}"
        elif e.kind == "equation":
            info = f"script={e.script!r}"
        else:
            g = e.geom
            info = ", ".join(f"{k}={g[k]}" for k in ("w", "h", "vert_off", "horz_off", "startPt", "endPt") if k in g)
        print(f"{e.eid:5} {e.kind:10} {str(e.parent):7} {info}")

    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump([asdict(e) for e in els], f, ensure_ascii=False, indent=2)
        print(f"\n저장: {args.json}")


if __name__ == "__main__":
    main()
