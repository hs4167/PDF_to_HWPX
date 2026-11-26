"""모델 출력(header.xml·section0.xml 텍스트) → HWPX 파일.

세 실험에 똑같이 적용되는 포장 단계만 담당한다. 문서 모양에 관한 규칙은 넣지 않는다.
  1. 응답 텍스트에서 <header_xml>…</header_xml>, <section0_xml>…</section0_xml> 추출
  2. 검사: XML 문법(lxml), section의 charPrIDRef·paraPrIDRef·borderFillIDRef·styleIDRef가 header에 있는지
  3. 손질: header의 itemCnt·fontCnt를 실제 개수에 맞춤, section의 linesegarray 내용을 비움(한글이 다시 계산)
  4. 빈 템플릿(mapping/template/blank.hwpx)의 나머지 파일과 함께 tools/pack_hwpx.py의 pack()으로 묶음
"""
from __future__ import annotations

import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

from lxml import etree

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "mapping" / "template" / "blank.hwpx"
sys.path.insert(0, str(REPO / "tools"))
from pack_hwpx import pack  # noqa: E402

HH = "http://www.hancom.co.kr/hwpml/2011/head"
HP = "http://www.hancom.co.kr/hwpml/2011/paragraph"
XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'

# header.xml 안에서 itemCnt를 갖는 목록 → 세는 자식 태그
COUNTED_LISTS = {
    "fontfaces": "fontface",
    "borderFills": "borderFill",
    "charProperties": "charPr",
    "tabProperties": "tabPr",
    "numberings": "numbering",
    "bullets": "bullet",
    "paraProperties": "paraPr",
    "styles": "style",
    "memoProperties": "memoPr",
    "trackChanges": "trackChange",
    "trackChangeAuthors": "trackChangeAuthor",
}
# section에서 참조 속성 → header의 정의 태그
REF_ATTRS = {
    "charPrIDRef": "charPr",
    "paraPrIDRef": "paraPr",
    "borderFillIDRef": "borderFill",
    "styleIDRef": "style",
}


def template_parts() -> dict[str, str]:
    """빈 템플릿의 header.xml, section0.xml 텍스트."""
    with zipfile.ZipFile(TEMPLATE) as z:
        return {
            "header.xml": z.read("Contents/header.xml").decode("utf-8"),
            "section0.xml": z.read("Contents/section0.xml").decode("utf-8"),
        }


# ---------- 1. 추출 ----------

def _strip_fence(s: str) -> str:
    s = s.strip()
    s = re.sub(r"^```(?:xml)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    return s.strip()


def extract_files(text: str) -> dict[str, str | None]:
    """<header_xml>·<section0_xml> 태그 안의 내용. 태그가 없으면 루트 태그로 찾는다."""
    out: dict[str, str | None] = {"header.xml": None, "section0.xml": None}
    for key, tag in (("header.xml", "header_xml"), ("section0.xml", "section0_xml")):
        m = re.search(rf"<{tag}>(.*?)</{tag}>", text, re.S)
        if m:
            out[key] = _strip_fence(m.group(1))
    if out["header.xml"] is None:
        m = re.search(r"(<\?xml[^>]*\?>\s*)?(<hh:head\b.*?</hh:head>)", text, re.S)
        if m:
            out["header.xml"] = m.group(2)
    if out["section0.xml"] is None:
        m = re.search(r"(<\?xml[^>]*\?>\s*)?(<hs:sec\b.*?</hs:sec>)", text, re.S)
        if m:
            out["section0.xml"] = m.group(2)
    for key, val in out.items():
        if val is not None and not val.lstrip().startswith("<?xml"):
            out[key] = XML_DECL + val.lstrip()
    return out


# ---------- 2. 검사 ----------

def parse(xml_text: str, name: str) -> tuple[etree._Element | None, str | None]:
    try:
        return etree.fromstring(xml_text.encode("utf-8")), None
    except etree.XMLSyntaxError as e:
        return None, f"{name} XML 문법 오류: {e}"


def validate(header_xml: str | None, section_xml: str | None) -> list[str]:
    """문제 목록(빈 리스트면 통과). 모델에게 그대로 돌려줄 수 있는 문장."""
    problems: list[str] = []
    if not header_xml:
        problems.append("<header_xml>…</header_xml>이 없습니다")
    if not section_xml:
        problems.append("<section0_xml>…</section0_xml>이 없습니다")
    if problems:
        return problems

    hroot, err = parse(header_xml, "header.xml")
    if err:
        problems.append(err)
    sroot, err = parse(section_xml, "section0.xml")
    if err:
        problems.append(err)
    if problems:
        return problems

    if etree.QName(hroot).localname != "head" or etree.QName(hroot).namespace != HH:
        problems.append("header.xml의 루트는 <hh:head>여야 합니다")
    if etree.QName(sroot).localname != "sec":
        problems.append("section0.xml의 루트는 <hs:sec>여야 합니다")

    defined: dict[str, set[str]] = {}
    for attr, tag in REF_ATTRS.items():
        defined[attr] = {el.get("id") for el in hroot.iter(f"{{{HH}}}{tag}") if el.get("id") is not None}
    missing: dict[str, set[str]] = {attr: set() for attr in REF_ATTRS}
    for el in sroot.iter():
        for attr in REF_ATTRS:
            v = el.get(attr)
            if v is not None and v not in defined[attr]:
                missing[attr].add(v)
    for attr, ids in missing.items():
        if ids:
            shown = ", ".join(sorted(ids, key=lambda s: (len(s), s))[:10])
            problems.append(
                f"section0.xml의 {attr}=\"{shown}\"가 header.xml에 정의되어 있지 않습니다 "
                f"(정의된 id: {', '.join(sorted(defined[attr], key=lambda s: (len(s), s)))})"
            )
    if not list(sroot.iter(f"{{{HP}}}p")):
        problems.append("section0.xml에 문단(<hp:p>)이 하나도 없습니다")
    return problems


# ---------- 3. 손질 ----------

def _serialize(root: etree._Element) -> str:
    return XML_DECL + etree.tostring(root, encoding="unicode")


def fix_header_counts(header_xml: str) -> str:
    root, err = parse(header_xml, "header.xml")
    if err:
        return header_xml
    for list_tag, item_tag in COUNTED_LISTS.items():
        for lst in root.iter(f"{{{HH}}}{list_tag}"):
            n = len([c for c in lst if etree.QName(c).localname == item_tag])
            lst.set("itemCnt", str(n))
    for ff in root.iter(f"{{{HH}}}fontface"):
        ff.set("fontCnt", str(len([c for c in ff if etree.QName(c).localname == "font"])))
    return _serialize(root)


def clear_linesegarray(section_xml: str) -> str:
    """줄 배치 정보를 비운다 → 한글이 열 때 다시 계산."""
    root, err = parse(section_xml, "section0.xml")
    if err:
        return section_xml
    for lsa in root.iter(f"{{{HP}}}linesegarray"):
        for c in list(lsa):
            lsa.remove(c)
        lsa.text = None
    return _serialize(root)


# ---------- 4. 묶기 ----------

def build_hwpx(header_xml: str, section_xml: str, out_path: Path) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="sun_hwpx_"))
    try:
        with zipfile.ZipFile(TEMPLATE) as z:
            z.extractall(tmp)
        (tmp / "Contents" / "header.xml").write_text(header_xml, encoding="utf-8")
        (tmp / "Contents" / "section0.xml").write_text(section_xml, encoding="utf-8")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        pack(tmp, out_path)
        return out_path
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def finalize(header_xml: str, section_xml: str) -> tuple[str, str]:
    """검사를 통과한 두 파일에 손질을 적용한 결과."""
    return fix_header_counts(header_xml), clear_linesegarray(section_xml)
