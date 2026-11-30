"""중간 산출물(JSON, 스키마 v0.3) → HWPX 매핑 도구

사용법:
    python mapping\\ir2hwpx.py 입력.json 출력.hwpx
    python mapping\\ir2hwpx.py 입력.json 출력.hwpx --images 그림폴더   ← image.src의 기준 폴더 (기본: JSON 폴더)
    python mapping\\ir2hwpx.py 입력.json --check                      ← 검사만 (파일을 만들지 않음)

동작:
    - 빈 한글 문서(template/blank.hwpx)를 바탕으로 header(정의)와 section0(본문)을 새로 씀
    - 스타일은 JSON의 styles를 header 정의로 옮기고, 본문은 그 번호를 참조
    - 줄 배치(linesegarray)는 계산하지 않고 비워 둠 → 한글이 열 때 다시 계산 (hwpx xml rule 3.7)
    - obs(관측값)는 XML에 넣지 않음

오류: 스키마 위반·없는 스타일 참조는 "경로: 이유" 형식으로 모아 출력하고 종료 코드 1
      (에이전트가 읽고 고칠 수 있도록 JSON 안 위치를 그대로 적음)
"""
import argparse
import copy
import json
import re
import sys
import zipfile
from pathlib import Path

from lxml import etree

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "template" / "blank.hwpx"
SCHEMA = HERE / "schema" / "ir_v0.3.schema.json"     # 0.2 문서도 통과 (새 항목은 모두 선택)

NS = {
    "hp": "http://www.hancom.co.kr/hwpml/2011/paragraph",
    "hh": "http://www.hancom.co.kr/hwpml/2011/head",
    "hc": "http://www.hancom.co.kr/hwpml/2011/core",
    "hs": "http://www.hancom.co.kr/hwpml/2011/section",
}
HP, HH, HC = (f"{{{NS[k]}}}" for k in ("hp", "hh", "hc"))
LANGS = ("hangul", "latin", "hanja", "japanese", "other", "symbol", "user")
FONT_LANGS = ("HANGUL", "LATIN", "HANJA", "JAPANESE", "OTHER", "SYMBOL", "USER")


def hu(mm: float) -> int:
    """mm → HWPUNIT (1mm = 7200/25.4)"""
    return int(round(mm * 7200 / 25.4))


def pt(v: float) -> int:
    """pt → HWPUNIT (1pt = 100)"""
    return int(round(v * 100))


class MapError(Exception):
    pass


def set_attrs(el, **kw):
    for k, v in kw.items():
        el.set(k, v)


# ---------------------------------------------------------------------------- 검사

def validate(doc) -> list:
    errs = []
    try:
        import jsonschema
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        v = jsonschema.Draft202012Validator(schema)
        for e in sorted(v.iter_errors(doc), key=lambda e: list(e.absolute_path)):
            path = "/".join(str(p) for p in e.absolute_path) or "(문서)"
            errs.append(f"{path}: {e.message[:200]}")
    except ImportError:
        print("알림: jsonschema가 없어 스키마 검사를 건너뜁니다 (pip install jsonschema)")
    if errs:
        return errs
    # 스타일 참조 검사
    st = doc["styles"]
    ids = {k: {s["id"] for s in st.get(k, [])} for k in ("char", "para", "cell", "shape", "lists")}

    def need(kind, val, path):
        if val is not None and val not in ids[kind]:
            errs.append(f"{path}: 정의되지 않은 {kind} 스타일 '{val}' (styles.{kind}에 있는 id: {sorted(ids[kind])[:10]})")

    seen = {}
    for i, p in enumerate(st.get("para", [])):
        if p.get("name"):
            need("char", p.get("charStyle"), f"styles/para/{i}/charStyle")
            if p["name"] in seen:
                errs.append(f"styles/para/{i}/name: 스타일 이름 '{p['name']}'이 styles/para/{seen[p['name']]}와 겹침")
            seen[p["name"]] = i
        h = p.get("heading") or {}
        if h.get("type") in ("number", "bullet"):
            if not h.get("list"):
                errs.append(f"styles/para/{i}/heading: {h['type']}에는 list(styles.lists의 id)가 필요")
            need("lists", h.get("list"), f"styles/para/{i}/heading/list")

    def walk_paras(paras, path):
        for i, p in enumerate(paras):
            pp = f"{path}/{i}"
            need("para", p.get("paraStyle"), pp + "/paraStyle")
            for j, it in enumerate(p.get("items", [])):
                ip = f"{pp}/items/{j}"
                if "charStyle" in it:
                    need("char", it["charStyle"], ip + "/charStyle")
                for key in ("table", "image", "textbox", "shape"):
                    if key in it:
                        o = it[key]
                        if key == "table":
                            for r, row in enumerate(o["rows"]):
                                for c, cell in enumerate(row["cells"]):
                                    need("cell", cell.get("cellStyle"), f"{ip}/table/rows/{r}/cells/{c}/cellStyle")
                                    walk_paras(cell["paragraphs"], f"{ip}/table/rows/{r}/cells/{c}/paragraphs")
                        if key in ("textbox", "shape"):
                            need("shape", o.get("shapeStyle"), f"{ip}/{key}/shapeStyle")
                        if key == "textbox":
                            walk_paras(o["paragraphs"], f"{ip}/textbox/paragraphs")
                        if "caption" in o:
                            walk_paras(o["caption"]["paragraphs"], f"{ip}/{key}/caption/paragraphs")
                if "note" in it:
                    walk_paras(it["paragraphs"], f"{ip}/paragraphs")

    for k in ("headers", "footers"):
        for i, h in enumerate(doc.get(k, [])):
            walk_paras(h["paragraphs"], f"{k}/{i}/paragraphs")
    for s, sec in enumerate(doc["sections"]):
        walk_paras(sec["paragraphs"], f"sections/{s}/paragraphs")
    return errs


# ---------------------------------------------------------------------------- header

class Header:
    """header.xml 정의 목록을 관리한다. 빈 문서의 정의(글자 모양 0~6, 문단 모양 0~19 등)는 그대로 두고 끝에 추가."""

    def __init__(self, root):
        self.root = root
        self.ref = root.find(f"{HH}refList")
        self.fontfaces = self.ref.find(f"{HH}fontfaces")
        self.border_fills = self.ref.find(f"{HH}borderFills")
        self.char_props = self.ref.find(f"{HH}charProperties")
        self.tab_props = self.ref.find(f"{HH}tabProperties")
        self.numberings = self.ref.find(f"{HH}numberings")
        self.para_props = self.ref.find(f"{HH}paraProperties")
        self.bullets = None
        self.styles = self.ref.find(f"{HH}styles")
        self.fonts = [f.get("face") for f in self.fontfaces.find(f"{HH}fontface")]
        self._bf_cache = {}

    # 글꼴
    def font_id(self, name: str) -> int:
        if name in self.fonts:
            return self.fonts.index(name)
        for ff in self.fontfaces:
            src = ff[0]
            new = copy.deepcopy(src)
            new.set("id", str(len(self.fonts)))
            new.set("face", name)
            for sub in new.findall(f"{HH}substFont"):
                new.remove(sub)
            ff.append(new)
            ff.set("fontCnt", str(len(ff)))
        self.fonts.append(name)
        return len(self.fonts) - 1

    # 테두리·배경 (borderFill)
    def border_fill(self, left=None, right=None, top=None, bottom=None, fill=None) -> int:
        key = json.dumps([left, right, top, bottom, fill], sort_keys=True)
        if key in self._bf_cache:
            return self._bf_cache[key]
        bid = len(self.border_fills) + 1                     # borderFill id는 1부터
        bf = etree.SubElement(self.border_fills, f"{HH}borderFill", id=str(bid), threeD="0",
                              shadow="0", centerLine="NONE", breakCellSeparateLine="0")
        etree.SubElement(bf, f"{HH}slash", type="NONE", Crooked="0", isCounter="0")
        etree.SubElement(bf, f"{HH}backSlash", type="NONE", Crooked="0", isCounter="0")
        for tag, b in (("leftBorder", left), ("rightBorder", right), ("topBorder", top), ("bottomBorder", bottom)):
            t, w, c = border_attrs(b)
            etree.SubElement(bf, f"{HH}{tag}", type=t, width=w, color=c)
        etree.SubElement(bf, f"{HH}diagonal", type="SOLID", width="0.1 mm", color="#000000")
        if fill:
            fb = etree.SubElement(bf, f"{HC}fillBrush")
            etree.SubElement(fb, f"{HC}winBrush", faceColor=fill.upper(), hatchColor="#000000", alpha="0")
        self.border_fills.set("itemCnt", str(len(self.border_fills)))
        self._bf_cache[key] = bid
        return bid

    # 글자 모양
    def char_pr(self, s: dict) -> int:
        base = self.char_props[0]
        cp = copy.deepcopy(base)
        cid = len(self.char_props)
        cp.set("id", str(cid))
        cp.set("height", str(pt(s["size"])))
        cp.set("textColor", s.get("color", "#000000").upper())
        cp.set("shadeColor", s["shade"].upper() if s.get("shade") else "none")
        fonts = s.get("fonts") or {}
        ref = cp.find(f"{HH}fontRef")
        for lang in LANGS:                                   # 언어별 글꼴, 없는 언어는 한글 글꼴 (v0.3)
            ref.set(lang, str(self.font_id(fonts.get(lang) or s["font"])))
        for name, val in (("spacing", str(int(round(s.get("spacing", 0))))),
                          ("ratio", str(int(round(s.get("ratio", 100)))))):
            el = cp.find(f"{HH}{name}")
            for lang in LANGS:
                el.set(lang, val)
        for tag in ("bold", "italic", "supscript", "subscript"):
            for el in cp.findall(f"{HH}{tag}"):
                cp.remove(el)
        ul = cp.find(f"{HH}underline")
        u = s.get("underline", "none")
        ul.set("type", "NONE" if u == "none" else "BOTTOM")
        ul.set("shape", {"none": "SOLID", "solid": "SOLID", "dash": "DASH", "dot": "DOT",
                         "wave": "WAVE", "double": "DOUBLE"}[u])
        cp.find(f"{HH}strikeout").set("shape", "SOLID" if s.get("strike") else "NONE")
        # 굵게·기울임은 offset 다음, 위·아래첨자는 맨 끝 (hwpx xml rule 3.16)
        off = cp.find(f"{HH}offset")
        pos = list(cp).index(off) + 1
        if s.get("italic"):
            cp.insert(pos, etree.Element(f"{HH}italic"))
        if s.get("bold"):
            cp.insert(pos, etree.Element(f"{HH}bold"))
        if s.get("script") == "super":
            cp.append(etree.Element(f"{HH}supscript"))
        elif s.get("script") == "sub":
            cp.append(etree.Element(f"{HH}subscript"))
        self.char_props.append(cp)
        self.char_props.set("itemCnt", str(len(self.char_props)))
        return cid

    # 탭 설정
    def tab_pr(self, stops: list) -> int:
        tid = len(self.tab_props)
        tp = etree.SubElement(self.tab_props, f"{HH}tabPr", id=str(tid), autoTabLeft="0", autoTabRight="0")
        for st in stops:
            sw = etree.SubElement(tp, f"{HP}switch")
            case = etree.SubElement(sw, f"{HP}case")
            case.set(f"{HP}required-namespace", "http://www.hancom.co.kr/hwpml/2016/HwpUnitChar")
            attrs = dict(type=st.get("type", "left").upper(), leader=st.get("leader", "none").upper())
            etree.SubElement(case, f"{HH}tabItem", pos=str(hu(st["pos"])), **attrs, unit="HWPUNIT")
            dft = etree.SubElement(sw, f"{HP}default")
            etree.SubElement(dft, f"{HH}tabItem", pos=str(hu(st["pos"]) * 2), **attrs)
        self.tab_props.set("itemCnt", str(len(self.tab_props)))
        return tid

    # 번호·글머리표
    def numbering(self, lst: dict) -> int:
        base = self.numberings[0]
        n = copy.deepcopy(base)
        nid = len(self.numberings) + 1                        # numbering id는 1부터
        n.set("id", str(nid))
        heads = n.findall(f"{HH}paraHead")
        levels = lst.get("levels", [])
        for i, ph in enumerate(heads):
            lv = levels[i] if i < len(levels) else None
            fmt = lv["format"] if lv else "".join(f"^{k + 1}." for k in range(i + 1))
            ph.text = fmt.replace("^10", "^:")
            ph.set("numFormat", (lv or {}).get("numFormat", "digit").upper())
            ph.set("start", str((lv or {}).get("start", 1)))
        self.numberings.append(n)
        self.numberings.set("itemCnt", str(len(self.numberings)))
        return nid

    def bullet(self, lst: dict) -> int:
        if self.bullets is None:
            self.bullets = etree.Element(f"{HH}bullets", itemCnt="0")
            self.numberings.addnext(self.bullets)            # numberings 다음, paraProperties 앞
        bid = len(self.bullets) + 1
        b = etree.SubElement(self.bullets, f"{HH}bullet", id=str(bid), char=lst.get("bullet", "●"), useImage="0")
        etree.SubElement(b, f"{HH}paraHead", level="0", align="LEFT", useInstWidth="0", autoIndent="1",
                         widthAdjust="0", textOffsetType="PERCENT", textOffset="50", numFormat="DIGIT",
                         charPrIDRef="4294967295", checkable="0")
        self.bullets.set("itemCnt", str(len(self.bullets)))
        return bid

    # 스타일 (이름 있는 문단 스타일)
    def style(self, name: str, para_id: int, char_id: int) -> int:
        for st in self.styles:
            if st.get("name") == name:                 # 한글 기본 스타일 이름이면 그 스타일 정의를 바꿈
                st.set("paraPrIDRef", str(para_id))
                st.set("charPrIDRef", str(char_id))
                return int(st.get("id"))
        sid = len(self.styles)
        etree.SubElement(self.styles, f"{HH}style", id=str(sid), type="PARA", name=name, engName="",
                         paraPrIDRef=str(para_id), charPrIDRef=str(char_id), nextStyleIDRef=str(sid),
                         langID="1042", lockForm="0")
        self.styles.set("itemCnt", str(len(self.styles)))
        return sid

    # 문단 모양
    def para_pr(self, s: dict, lists: dict) -> int:
        base = self.para_props[0]
        pp = copy.deepcopy(base)
        pid = len(self.para_props)
        pp.set("id", str(pid))
        if s.get("tabStops"):
            pp.set("tabPrIDRef", str(self.tab_pr(s["tabStops"])))
        pp.find(f"{HH}align").set("horizontal", s["align"].upper())
        h = s.get("heading") or {"type": "none"}
        hd = pp.find(f"{HH}heading")
        level = str(h.get("level", 1) - 1)
        if h["type"] == "outline":
            set_attrs(hd, type="OUTLINE", idRef="0", level=level)
        elif h["type"] in ("number", "bullet"):
            set_attrs(hd, type=h["type"].upper(), idRef=str(lists[h["list"]]), level=level)
        pp.find(f"{HH}breakSetting").set("breakNonLatinWord", "KEEP_WORD" if s.get("keepWord", True) else "BREAK_WORD")
        ls = s.get("lineSpacing") or {}
        ltype = ls.get("type", "percent")
        lval = ls.get("value", 160)
        for part, mul in (("case", 1), ("default", 2)):     # case = 실제 값, default = 2배 (rule 2.9)
            blk = pp.find(f".//{HP}{part}")
            m = blk.find(f"{HH}margin")
            for tag, val in (("intent", hu(s.get("indentFirst", 0))), ("left", hu(s.get("indentLeft", 0))),
                             ("right", hu(s.get("indentRight", 0))), ("prev", pt(s.get("spaceBefore", 0))),
                             ("next", pt(s.get("spaceAfter", 0)))):
                m.find(f"{HC}{tag}").set("value", str(val * mul))
            sp = blk.find(f"{HH}lineSpacing")
            if ltype == "fixed":
                set_attrs(sp, type="FIXED", value=str(pt(lval) * mul))
            else:
                set_attrs(sp, type="PERCENT", value=str(int(round(lval))))
        self.para_props.append(pp)
        self.para_props.set("itemCnt", str(len(self.para_props)))
        return pid


BORDER_TYPES = {"none": "NONE", "solid": "SOLID", "dash": "DASH", "dot": "DOT", "double": "DOUBLE",
                "double_slim": "DOUBLE_SLIM", "thick_thin": "THICK_THIN", "thin_thick": "THIN_THICK"}
WIDTHS = (0.1, 0.12, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.7, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0)


def border_attrs(b):
    b = b or {}
    w = min(WIDTHS, key=lambda x: abs(x - b.get("width", 0.12)))     # 한글이 쓰는 굵기 목록 중 가까운 값
    ws = f"{w:g}"
    if "." not in ws:
        ws += ".0"                                                     # 한글 표기: "2.0 mm"
    return BORDER_TYPES[b.get("type", "solid")], f"{ws} mm", b.get("color", "#000000").upper()


# ---------------------------------------------------------------------------- section

WRAP = {"top_bottom": "TOP_AND_BOTTOM", "square": "SQUARE", "in_front": "IN_FRONT_OF_TEXT", "behind": "BEHIND_TEXT"}


class Builder:
    def __init__(self, doc, header: Header, image_dir: Path):
        self.doc = doc
        self.h = header
        self.image_dir = image_dir
        self.bins = {}              # BinData 경로 → (item id, bytes)
        self.bin_by_src = {}
        self.inst = 200000000
        self.counters = {"TABLE": 0, "PICTURE": 0, "FOOTNOTE": 0, "ENDNOTE": 0}
        self.hf_id = 0
        lists = {}
        for lst in doc["styles"].get("lists", []):
            lists[lst["id"]] = header.numbering(lst) if lst["type"] == "number" else header.bullet(lst)
        self.char = {s["id"]: header.char_pr(s) for s in doc["styles"]["char"]}
        self.char_size = {s["id"]: s["size"] for s in doc["styles"]["char"]}
        self.char_color = {s["id"]: s.get("color", "#000000") for s in doc["styles"]["char"]}
        self.para = {s["id"]: header.para_pr(s, lists) for s in doc["styles"]["para"]}
        # 문단 스타일 번호: 이름이 있으면 그 스타일, 개요 문단은 기본 "개요 n"(id n+1), 나머지는 기본값(바탕글 등)
        self.style_of = {}
        for s in doc["styles"]["para"]:
            if s.get("name"):
                self.style_of[s["id"]] = str(header.style(s["name"], self.para[s["id"]], self.char[s["charStyle"]]))
            elif (s.get("heading") or {}).get("type") == "outline":
                self.style_of[s["id"]] = str(min(s["heading"].get("level", 1), 10) + 1)
        self.cell_styles = {s["id"]: s for s in doc["styles"].get("cell", [])}
        self.shape_styles = {s["id"]: s for s in doc["styles"].get("shape", [])}
        self.table_bf = header.border_fill({}, {}, {}, {})              # 표 자체 (검은 실선 0.12)
        page = doc["page"]
        self.body_w = hu(page["width"] - page["margin"]["left"] - page["margin"]["right"])
        self.default_char = next(iter(self.char.values()), 0)

    def next_inst(self):
        self.inst += 2
        return self.inst

    # ---- 문단
    def paragraph(self, p: dict, style_id="0"):
        style_id = self.style_of.get(p["paraStyle"], style_id)
        el = etree.Element(f"{HP}p", id="0", paraPrIDRef=str(self.para[p["paraStyle"]]), styleIDRef=style_id,
                           pageBreak="1" if p.get("pageBreakBefore") else "0",
                           columnBreak="1" if p.get("columnBreakBefore") else "0", merged="0")
        run, t = None, None
        last_cp = self.default_char

        def new_run(cp):
            nonlocal run, t
            run = etree.SubElement(el, f"{HP}run", charPrIDRef=str(cp))
            t = None

        def text_node():
            nonlocal t
            if t is None:
                t = etree.SubElement(run, f"{HP}t")
            return t

        def add_text(node, s):
            if len(node):
                node[-1].tail = (node[-1].tail or "") + s
            else:
                node.text = (node.text or "") + s

        for it in p.get("items", []):
            if "text" in it:
                cp = self.char[it["charStyle"]]
                last_cp = cp
                if run is None or run.get("charPrIDRef") != str(cp) or t is None:
                    new_run(cp)
                node = text_node()
                if it.get("highlight"):
                    etree.SubElement(node, f"{HP}markpenBegin", color=it["highlight"].upper())
                add_text(node, it["text"])
                if it.get("highlight"):
                    etree.SubElement(node, f"{HP}markpenEnd")
            elif "control" in it:
                c = it["control"]
                if run is None:
                    new_run(last_cp)
                if c == "autoNumber":
                    t = None
                    run.append(self.auto_num(self.caption_kind or "TABLE"))
                    continue
                node = text_node()
                if c == "lineBreak":
                    etree.SubElement(node, f"{HP}lineBreak")
                elif c == "tab":
                    etree.SubElement(node, f"{HP}tab", width="4000", leader="0", type="1")
                elif c == "fixedSpace":
                    etree.SubElement(node, f"{HP}fwSpace")
            else:
                cp = self.char.get(it.get("charStyle"), last_cp)
                new_run(cp)
                run.append(self.inline_object(it))
                etree.SubElement(run, f"{HP}t")
                t = None
        if run is None:
            new_run(last_cp)
            etree.SubElement(run, f"{HP}t")
        etree.SubElement(el, f"{HP}linesegarray")      # 비워 두면 한글이 줄 배치를 다시 계산
        return el

    caption_kind = None

    def paragraphs(self, parent, paras, style_id="0"):
        for p in paras:
            parent.append(self.paragraph(p, style_id))

    def sublist(self, parent, paras, vAlign="TOP", style_id="0", **extra):
        sl = etree.SubElement(parent, f"{HP}subList", id="", textDirection="HORIZONTAL", lineWrap="BREAK",
                              vertAlign=vAlign, linkListIDRef="0", linkListNextIDRef="0",
                              textWidth=str(extra.get("textWidth", 0)), textHeight=str(extra.get("textHeight", 0)),
                              hasTextRef="0", hasNumRef="0")
        # 빈 칸·글상자 등 문단이 없으면 빈 문단 하나 (문단 없는 subList는 한글이 열지 못함, 본문과 같은 처리)
        self.paragraphs(sl, paras or [{"paraStyle": next(iter(self.para)), "items": []}], style_id)
        return sl

    def auto_num(self, kind):
        self.counters[kind] += 1
        ctrl = etree.Element(f"{HP}ctrl")
        an = etree.SubElement(ctrl, f"{HP}autoNum", num=str(self.counters[kind]), numType=kind)
        etree.SubElement(an, f"{HP}autoNumFormat", type="DIGIT", userChar="", prefixChar="",
                         suffixChar=")" if kind in ("FOOTNOTE", "ENDNOTE") else "", supscript="0")
        return ctrl

    # ---- 배치
    def pos(self, parent, pl: dict, kind: str):
        mode = pl.get("mode")
        if mode == "inline":
            a = dict(treatAsChar="1", flowWithText="1", allowOverlap="0", vertRelTo="PARA", horzRelTo="PARA",
                     vertOffset="0", horzOffset="0")
        elif mode == "fixed":            # 용지 왼쪽 위 기준 mm → 종이(PAPER) 기준 (rule 4.4)
            a = dict(treatAsChar="0", flowWithText="0", allowOverlap="1", vertRelTo="PAPER", horzRelTo="PAPER",
                     vertOffset=str(hu(pl["y"])), horzOffset=str(hu(pl["x"])))
        else:                            # flow: 붙은 문단 기준, 단 폭 (표 기본값, rule 3.11)
            a = dict(treatAsChar="0", flowWithText="1", allowOverlap="0", vertRelTo="PARA", horzRelTo="COLUMN",
                     vertOffset=str(hu(pl.get("y", 0))), horzOffset=str(hu(pl.get("x", 0))))
        etree.SubElement(parent, f"{HP}pos", treatAsChar=a["treatAsChar"], affectLSpacing="0",
                         flowWithText=a["flowWithText"], allowOverlap=a["allowOverlap"], holdAnchorAndSO="0",
                         vertRelTo=a["vertRelTo"], horzRelTo=a["horzRelTo"], vertAlign="TOP", horzAlign="LEFT",
                         vertOffset=a["vertOffset"], horzOffset=a["horzOffset"])

    def wrap(self, pl, default):
        return WRAP.get((pl or {}).get("wrap"), default)

    # ---- 개체
    def inline_object(self, it):
        if "equation" in it:
            return self.equation(it)
        if "table" in it:
            return self.table(it["table"])
        if "image" in it:
            return self.picture(it["image"])
        if "textbox" in it:
            return self.shape_obj(it["textbox"].get("kind", "rect"), it["textbox"], textbox=True)
        if "shape" in it:
            return self.shape_obj(it["shape"]["kind"], it["shape"])
        if "note" in it:
            return self.note(it)
        raise MapError(f"알 수 없는 조각: {list(it)}")

    def equation(self, it):
        size = self.char_size.get(it["charStyle"], 10)
        script = it["equation"]
        el = etree.Element(f"{HP}equation", id=str(self.next_inst()), zOrder="0", numberingType="EQUATION",
                           textWrap="TOP_AND_BOTTOM", textFlow="BOTH_SIDES", lock="0", dropcapstyle="None",
                           version="Equation Version 60", baseLine=str(int(round(it.get("baseline", 85)))),
                           textColor=self.char_color.get(it["charStyle"], "#000000").upper(),
                           baseUnit=str(pt(size)), lineMode="CHAR", font="HancomEQN")
        # 크기: JSON에 있으면 그 값 (PDF 수식 글자 상자), 없으면 대략값. 한글은 열 때 저장된 크기로 그리고
        # 수식을 편집할 때만 다시 계산하므로 정확해야 함 (대략값이면 처음 열 때 띄어쓰기가 틀어져 보임)
        w = hu(it["width"]) if it.get("width") else max(1, len(re.sub(r"\s+", "", script))) * pt(size) // 2
        h = hu(it["height"]) if it.get("height") else int(pt(size) * 2.3)
        etree.SubElement(el, f"{HP}sz", width=str(w), widthRelTo="ABSOLUTE", height=str(h),
                         heightRelTo="ABSOLUTE", protect="0")
        self.pos(el, {"mode": "inline"}, "equation")
        etree.SubElement(el, f"{HP}outMargin", left="56", right="56", top="0", bottom="0")
        etree.SubElement(el, f"{HP}shapeComment").text = "수식입니다."
        sc = etree.SubElement(el, f"{HP}script")
        sc.text = script
        if script != script.strip():
            sc.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        return el

    def caption(self, parent, cap, kind, width):
        c = etree.SubElement(parent, f"{HP}caption", side=cap.get("side", "bottom").upper(), fullSz="0",
                             width="8504", gap="850", lastWidth=str(width))
        self.caption_kind = kind
        self.sublist(c, cap["paragraphs"], "TOP", style_id="22")       # 기본 스타일 "캡션"
        self.caption_kind = None

    def table(self, tb):
        cols = [hu(w) for w in tb["colWidths"]]
        nrows = len(tb["rows"])
        heights = [hu(h) for h in tb.get("rowHeights", [])] or [0] * nrows
        heights = [h or 1882 for h in heights]                 # 생략 시 한 줄 높이 정도 (한글이 내용에 맞게 늘림, 확인 필요)
        # 칸 주소 계산 (병합으로 가려진 칸 건너뛰기)
        occ = set()
        cells = []
        for r, row in enumerate(tb["rows"]):
            c = 0
            for cell in row["cells"]:
                while (r, c) in occ:
                    c += 1
                rs, cs = cell.get("rowSpan", 1), cell.get("colSpan", 1)
                for dr in range(rs):
                    for dc in range(cs):
                        occ.add((r + dr, c + dc))
                cells.append((r, c, rs, cs, cell))
                c += cs
        ncols = len(cols)
        if any(c + cs > ncols for _, c, _, cs, _ in cells):
            raise MapError("표: colWidths 개수보다 칸이 많음 (colSpan 확인)")
        # 맞닿은 변 맞추기: 기본값(실선 0.12)이 아닌 쪽을 우선
        edges = {}

        def put(key, b):
            if b is None:
                return
            if key not in edges or edges[key] in (None, {}) or (b and b != {} and not is_default(b)):
                edges[key] = b

        def is_default(b):
            return border_attrs(b) == border_attrs({})

        for r, c, rs, cs, cell in cells:
            st = self.cell_styles.get(cell.get("cellStyle"), {})
            for dc in range(cs):
                put(("h", r, c + dc), st.get("top"))
                put(("h", r + rs, c + dc), st.get("bottom"))
            for dr in range(rs):
                put(("v", r + dr, c), st.get("left"))
                put(("v", r + dr, c + cs), st.get("right"))

        pl = tb.get("placement", {"mode": "flow"})
        width, height = sum(cols), sum(heights)
        el = etree.Element(f"{HP}tbl", id=str(self.next_inst()), zOrder="0", numberingType="TABLE",
                           textWrap=self.wrap(pl, "TOP_AND_BOTTOM"), textFlow="BOTH_SIDES", lock="0",
                           dropcapstyle="None", pageBreak="CELL", repeatHeader="1", rowCnt=str(nrows),
                           colCnt=str(ncols), cellSpacing="0", borderFillIDRef=str(self.table_bf), noAdjust="0")
        etree.SubElement(el, f"{HP}sz", width=str(width), widthRelTo="ABSOLUTE", height=str(height),
                         heightRelTo="ABSOLUTE", protect="0")
        self.pos(el, pl, "table")
        etree.SubElement(el, f"{HP}outMargin", left="283", right="283", top="283", bottom="283")
        if tb.get("caption"):
            self.caption(el, tb["caption"], "TABLE", width)
        etree.SubElement(el, f"{HP}inMargin", left="510", right="510", top="141", bottom="141")
        for r in range(nrows):
            tr = etree.SubElement(el, f"{HP}tr")
            for rr, c, rs, cs, cell in cells:
                if rr != r:
                    continue
                st = self.cell_styles.get(cell.get("cellStyle"), {})
                bf = self.h.border_fill(
                    edges.get(("v", r, c)), edges.get(("v", r, c + cs)),
                    edges.get(("h", r, c)), edges.get(("h", r + rs, c)), st.get("fill"))
                pad = st.get("padding")
                tc = etree.SubElement(tr, f"{HP}tc", name="", header="0", hasMargin="1" if pad else "0",
                                      protect="0", editable="0", dirty="0", borderFillIDRef=str(bf))
                self.sublist(tc, cell["paragraphs"], st.get("vAlign", "center").upper())
                etree.SubElement(tc, f"{HP}cellAddr", colAddr=str(c), rowAddr=str(r))
                etree.SubElement(tc, f"{HP}cellSpan", colSpan=str(cs), rowSpan=str(rs))
                etree.SubElement(tc, f"{HP}cellSz", width=str(sum(cols[c:c + cs])), height=str(sum(heights[r:r + rs])))
                m = {k: hu(v) for k, v in (pad or {}).items()}
                etree.SubElement(tc, f"{HP}cellMargin", left=str(m.get("left", 510)), right=str(m.get("right", 510)),
                                 top=str(m.get("top", 141)), bottom=str(m.get("bottom", 141)))
        return el

    def shape_common(self, el, w, h):
        etree.SubElement(el, f"{HP}offset", x="0", y="0")
        etree.SubElement(el, f"{HP}orgSz", width=str(w), height=str(h))
        etree.SubElement(el, f"{HP}curSz", width="0", height="0")
        etree.SubElement(el, f"{HP}flip", horizontal="0", vertical="0")
        etree.SubElement(el, f"{HP}rotationInfo", angle="0", centerX=str(w // 2), centerY=str(h // 2), rotateimage="1")
        ri = etree.SubElement(el, f"{HP}renderingInfo")
        for m in ("transMatrix", "scaMatrix", "rotMatrix"):
            etree.SubElement(ri, f"{HC}{m}", e1="1", e2="0", e3="0", e4="0", e5="1", e6="0")

    def tail(self, el, w, h, pl, comment):
        etree.SubElement(el, f"{HP}sz", width=str(w), widthRelTo="ABSOLUTE", height=str(h), heightRelTo="ABSOLUTE",
                         protect="0")
        self.pos(el, pl, "shape")
        etree.SubElement(el, f"{HP}outMargin", left="0", right="0", top="0", bottom="0")
        etree.SubElement(el, f"{HP}shapeComment").text = comment

    def picture(self, im):
        src = Path(im["src"])
        if not src.is_absolute():
            src = self.image_dir / src
        if not src.is_file():
            raise MapError(f"그림 파일 없음: {src}")
        data = src.read_bytes()
        ext = src.suffix.lower().lstrip(".") or "png"
        if str(src) not in self.bin_by_src:
            item = f"image{len(self.bins) + 1}"
            self.bins[f"BinData/{item}.{ext}"] = (item, data, ext)
            self.bin_by_src[str(src)] = item
        item = self.bin_by_src[str(src)]
        try:
            from PIL import Image
            with Image.open(src) as img:
                pw, ph = img.size
        except Exception:
            pw, ph = 100, 100
        dw, dh = pw * 75, ph * 75
        w, h = hu(im["width"]), hu(im["height"])
        pl = im.get("placement", {"mode": "inline"})
        inst = self.next_inst()
        el = etree.Element(f"{HP}pic", id=str(inst + 0x3FFFFFFF), zOrder="0", numberingType="PICTURE",
                           textWrap=self.wrap(pl, "TOP_AND_BOTTOM"), textFlow="BOTH_SIDES", lock="0",
                           dropcapstyle="None", href="", groupLevel="0", instid=str(inst), reverse="0")
        self.shape_common(el, w, h)
        etree.SubElement(el, f"{HC}img", binaryItemIDRef=item, bright="0", contrast="0", effect="REAL_PIC", alpha="0")
        rect = etree.SubElement(el, f"{HP}imgRect")
        for i, (x, y) in enumerate(((0, 0), (w, 0), (w, h), (0, h))):
            etree.SubElement(rect, f"{HC}pt{i}", x=str(x), y=str(y))
        cr = im.get("crop", {})
        etree.SubElement(el, f"{HP}imgClip", left=str(int(cr.get("left", 0) * dw)),
                         right=str(int((1 - cr.get("right", 0)) * dw)), top=str(int(cr.get("top", 0) * dh)),
                         bottom=str(int((1 - cr.get("bottom", 0)) * dh)))
        etree.SubElement(el, f"{HP}inMargin", left="0", right="0", top="0", bottom="0")
        etree.SubElement(el, f"{HP}imgDim", dimwidth=str(dw), dimheight=str(dh))
        etree.SubElement(el, f"{HP}effects")
        self.tail(el, w, h, pl, "그림입니다.")
        if im.get("caption"):
            self.caption(el, im["caption"], "PICTURE", w)
        return el

    def shape_obj(self, kind, o, textbox=False):
        st = self.shape_styles.get(o.get("shapeStyle"), {})
        line = st.get("line") or {}
        pl = o["placement"]
        pts = None
        if kind == "line":
            (x1, y1), (x2, y2) = o.get("start", [pl["x"], pl["y"]]), o.get("end", [pl["x"], pl["y"]])
            pl = {**pl, "mode": "fixed", "x": min(x1, x2), "y": min(y1, y2)}
            w, h = hu(abs(x2 - x1)), hu(abs(y2 - y1))
        elif kind == "polygon":                     # 꼭짓점(용지 기준 mm) → 감싸는 상자 기준 HWPUNIT (v0.3)
            pts = [list(p) for p in o["points"]]
            if pts[0] != pts[-1]:
                pts.append(pts[0])                  # 한글은 닫는 점까지 저장
            x0, y0 = min(p[0] for p in pts), min(p[1] for p in pts)
            pl = {**pl, "mode": "fixed", "x": x0, "y": y0} if pl.get("mode") != "inline" else pl
            w, h = hu(max(p[0] for p in pts) - x0), hu(max(p[1] for p in pts) - y0)
        else:
            w, h = hu(o["width"]), hu(o["height"])
        inst = self.next_inst()
        attrs = dict(id=str(inst + 0x3FFFFFFF), zOrder="0", numberingType="PICTURE",
                     textWrap=self.wrap(pl, "IN_FRONT_OF_TEXT"), textFlow="BOTH_SIDES", lock="0",
                     dropcapstyle="None", href="", groupLevel="0", instid=str(inst))
        if kind == "rect":
            attrs["ratio"] = str(int(round(o.get("round", 0))))       # 모서리 둥글기 % (v0.3)
        el = etree.Element(f"{HP}{kind}", **attrs)
        self.shape_common(el, w, h)
        lt = BORDER_TYPES.get(line.get("type", "solid"), "SOLID")
        ends = {"none": "NORMAL", "arrow": "ARROW", "spear": "SPEAR", "concave_arrow": "CONCAVE_ARROW",
                "diamond": "EMPTY_DIAMOND", "circle": "EMPTY_CIRCLE", "box": "EMPTY_BOX"}
        size = {"small": "SMALL_SMALL", "medium": "MEDIUM_MEDIUM", "large": "LARGE_LARGE"}
        etree.SubElement(el, f"{HP}lineShape", color=line.get("color", "#000000").upper(),
                         width=str(hu(line.get("width", 0.12)) if lt != "NONE" else 0), style=lt,
                         endCap=line.get("cap", "flat").upper(),
                         headStyle=ends[line.get("head", "none")], tailStyle=ends[line.get("tail", "none")],
                         headfill="1", tailfill="1", headSz=size[line.get("headSize", "medium")],
                         tailSz=size[line.get("tailSize", "medium")], outlineStyle="NORMAL", alpha="0")
        if kind != "line":
            # 채우기가 없으면 투명 (예전에는 글상자를 흰색 불투명으로 만들어 뒤의 선·글자를 가렸음)
            fb = etree.SubElement(el, f"{HC}fillBrush")
            etree.SubElement(fb, f"{HC}winBrush", faceColor=(st.get("fill") or "#FFFFFF").upper(), hatchColor="#000000",
                             alpha="0" if st.get("fill") else "255")
        etree.SubElement(el, f"{HP}shadow", type="NONE", color="#B2B2B2", offsetX="0", offsetY="0", alpha="0")
        if textbox:
            dt = etree.SubElement(el, f"{HP}drawText", lastWidth=str(w), name="", editable="0")
            self.sublist(dt, o["paragraphs"], o.get("vAlign", "center").upper())
            m = str(hu(o.get("padding", 1)))
            etree.SubElement(dt, f"{HP}textMargin", left=m, right=m, top=m, bottom=m)
        if kind == "line":
            sx, sy = hu(x1) - hu(min(x1, x2)), hu(y1) - hu(min(y1, y2))
            ex, ey = hu(x2) - hu(min(x1, x2)), hu(y2) - hu(min(y1, y2))
            etree.SubElement(el, f"{HC}startPt", x=str(sx), y=str(sy))
            etree.SubElement(el, f"{HC}endPt", x=str(ex), y=str(ey))
            comment = "선입니다."
        elif kind == "rect":
            for i, (x, y) in enumerate(((0, 0), (w, 0), (w, h), (0, h))):
                etree.SubElement(el, f"{HC}pt{i}", x=str(x), y=str(y))
            comment = "사각형입니다."
        elif kind == "polygon":
            for px, py in pts:
                etree.SubElement(el, f"{HC}pt", x=str(hu(px) - hu(x0)), y=str(hu(py) - hu(y0)))
            comment = "다각형입니다."
        else:
            for tag, (x, y) in (("center", (w // 2, h // 2)), ("ax1", (w, h // 2)), ("ax2", (w // 2, 0)),
                                ("start1", (0, 0)), ("end1", (0, 0)), ("start2", (0, 0)), ("end2", (0, 0))):
                etree.SubElement(el, f"{HC}{tag}", x=str(x), y=str(y))
            comment = "타원입니다."
        self.tail(el, w, h, pl, comment)
        return el

    def note(self, it):
        kind = "FOOTNOTE" if it["note"] == "footnote" else "ENDNOTE"
        if self.counters[kind] == 0:                 # 시작 번호 (v0.3 startNumbers)
            self.counters[kind] = (self.doc.get("startNumbers") or {}).get(it["note"], 1) - 1
        self.counters[kind] += 1
        ctrl = etree.Element(f"{HP}ctrl")
        tag = "footNote" if kind == "FOOTNOTE" else "endNote"
        n = etree.SubElement(ctrl, f"{HP}{tag}", number=str(self.counters[kind]), suffixChar="41",
                             instId=str(self.next_inst()))
        sl = self.sublist(n, it["paragraphs"], "TOP", style_id="15" if kind == "FOOTNOTE" else "16")
        # 내용 첫 문단 맨 앞에 번호 컨트롤 (rule 3.14)
        if len(sl):
            first_run = sl[0].find(f"{HP}run")
            num = etree.Element(f"{HP}ctrl")
            an = etree.SubElement(num, f"{HP}autoNum", num=str(self.counters[kind]), numType=kind)
            etree.SubElement(an, f"{HP}autoNumFormat", type="DIGIT", userChar="", prefixChar="", suffixChar=")",
                             supscript="0")
            first_run.insert(0, num)
        return ctrl

    def header_footer(self, tag, hf):
        self.hf_id += 1
        ctrl = etree.Element(f"{HP}ctrl")
        el = etree.SubElement(ctrl, f"{HP}{tag}", id=str(self.hf_id), applyPageType=hf.get("apply", "both").upper())
        m = self.doc["page"]["margin"]
        self.sublist(el, hf["paragraphs"], "TOP" if tag == "header" else "BOTTOM", style_id="14",
                     textWidth=self.body_w, textHeight=hu(m["header" if tag == "header" else "footer"]))
        return ctrl


# ---------------------------------------------------------------------------- 문서

def build(doc: dict, image_dir: Path):
    with zipfile.ZipFile(TEMPLATE) as z:
        infos = z.infolist()
        files = {i.filename: z.read(i.filename) for i in infos}
    header_root = etree.fromstring(files["Contents/header.xml"])
    sec = etree.fromstring(files["Contents/section0.xml"])
    h = Header(header_root)
    b = Builder(doc, h, image_dir)

    # 구역 설정 (용지·여백·단)
    first = sec.find(f"{HP}p")
    sec_run = first.find(f"{HP}run")
    secpr = sec_run.find(f"{HP}secPr")
    page = doc["page"]
    pp = secpr.find(f"{HP}pagePr")
    pp.set("width", str(hu(page["width"])))
    pp.set("height", str(hu(page["height"])))
    if page.get("landscape"):
        pp.set("landscape", "NARROWLY")
    mg = pp.find(f"{HP}margin")
    for k in ("header", "footer", "left", "right", "top", "bottom"):
        mg.set(k, str(hu(page["margin"][k])))
    mg.set("gutter", str(hu(page["margin"].get("gutter", 0))))
    sn = doc.get("startNumbers") or {}                # 시작 번호 (v0.3): 쪽 번호, 각주·미주 번호
    if sn.get("page"):
        secpr.find(f"{HP}startNum").set("page", str(sn["page"]))
    for key, tag in (("footnote", "footNotePr"), ("endnote", "endNotePr")):
        if sn.get(key):
            num = secpr.find(f"{HP}{tag}/{HP}numbering")
            if num is not None:
                num.set("newNum", str(sn[key]))

    def col_pr(cols):
        c = etree.Element(f"{HP}colPr", id="", type="NEWSPAPER", layout="LEFT", colCount=str(cols.get("count", 1)),
                          sameSz="1", sameGap=str(hu(cols.get("gap", 8)) if cols.get("count", 1) > 1 else 0))
        if cols.get("line"):
            t, w, col = border_attrs(cols["line"])
            etree.SubElement(c, f"{HP}colLine", type=t, width=w, color=col)
        return c

    secs = doc["sections"]
    first_cols = secs[0].get("columns", {})
    old = sec_run.find(f"{HP}ctrl")
    old.remove(old.find(f"{HP}colPr"))
    old.append(col_pr(first_cols))

    # 본문 문단
    body = []
    for si, s in enumerate(secs):
        paras = [b.paragraph(p) for p in s["paragraphs"]] or [b.paragraph({"paraStyle": next(iter(b.para)), "items": []})]
        if si > 0:                                   # 단 개수가 바뀌는 곳: 그 문단 첫 run에 새 단 설정 (확인 필요)
            run = paras[0].find(f"{HP}run")
            ctrl = etree.Element(f"{HP}ctrl")
            ctrl.append(col_pr(s.get("columns", {})))
            run.insert(0, ctrl)
        body += paras
    if not body:
        raise MapError("sections/0/paragraphs: 문단이 하나도 없음")

    # 첫 문단: 템플릿 첫 문단의 secPr run을 첫 본문 문단 맨 앞에 붙임
    head = body[0]
    for k in ("paraPrIDRef", "styleIDRef", "pageBreak", "columnBreak"):
        first.set(k, head.get(k))
    for child in list(first):
        if child is not sec_run:
            first.remove(child)
    for child in list(head):
        first.append(child)
    body[0] = first

    # 머리말·꼬리말·쪽 번호: 시작 쪽 문단의 run 안 컨트롤 (rule 3.13, 3.17)
    starts = [0]
    for i, p in enumerate(body):
        if p.get("pageBreak") == "1":
            starts.append(i)

    def host_run(start_page):
        idx = starts[min(start_page, len(starts)) - 1]
        p = body[idx]
        runs = p.findall(f"{HP}run")
        if idx == 0:                     # 첫 문단은 secPr run 다음 run
            if len(runs) < 2:
                r = etree.Element(f"{HP}run", charPrIDRef="0")
                runs[0].addnext(r)
                return r
            return runs[1]
        return runs[0]

    ctrls = []
    if doc.get("pageNumber"):
        pn = doc["pageNumber"]
        c = etree.Element(f"{HP}ctrl")
        etree.SubElement(c, f"{HP}pageNum", pos=pn["position"].replace("-", "_").upper(), formatType="DIGIT",
                         sideChar=pn.get("side", ""))
        ctrls.append((1, c))
    for hf in doc.get("headers", []):
        ctrls.append((hf.get("startPage", 1), b.header_footer("header", hf)))
    for hf in doc.get("footers", []):
        ctrls.append((hf.get("startPage", 1), b.header_footer("footer", hf)))
    inserted = {}
    for sp, c in ctrls:
        r = host_run(sp)
        k = id(r)
        r.insert(inserted.get(k, 0), c)
        inserted[k] = inserted.get(k, 0) + 1

    for p in list(sec):
        sec.remove(p)
    for p in body:
        sec.append(p)

    # 파일 다시 쓰기
    def dump(root, raw):
        decl = raw[: raw.index(b"?>") + 2] if raw.startswith(b"<?xml") else b'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
        return decl + etree.tostring(root, encoding="utf-8")

    out = dict(files)
    out["Contents/header.xml"] = dump(header_root, files["Contents/header.xml"])
    out["Contents/section0.xml"] = dump(sec, files["Contents/section0.xml"])
    if b.bins:
        hpf = out["Contents/content.hpf"].decode("utf-8")
        mt = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "bmp": "image/bmp", "gif": "image/gif"}
        items = "".join(f'<opf:item id="{iid}" href="{path}" media-type="{mt.get(ext, "image/" + ext)}" isEmbeded="1"/>'
                        for path, (iid, _, ext) in b.bins.items())
        hpf = hpf.replace("</opf:manifest>", items + "</opf:manifest>", 1)
        out["Contents/content.hpf"] = hpf.encode("utf-8")
    return out, infos, b.bins


def write(out, infos, bins, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dst, "w") as z:
        z.writestr("mimetype", out["mimetype"], compress_type=zipfile.ZIP_STORED)
        for i in infos:
            if i.filename == "mimetype":
                continue
            z.writestr(i.filename, out[i.filename], compress_type=i.compress_type)
            if i.filename == "Contents/header.xml":          # 그림은 header 다음, section 앞 (rule 3.12)
                for path, (_, data, _) in bins.items():
                    z.writestr(path, data, compress_type=zipfile.ZIP_STORED)


def convert(json_path: Path, out_path: Path, image_dir: Path = None) -> list:
    doc = json.loads(Path(json_path).read_text(encoding="utf-8"))
    errs = validate(doc)
    if errs:
        return errs
    try:
        out, infos, bins = build(doc, Path(image_dir or Path(json_path).parent))
    except MapError as e:
        return [str(e)]
    write(out, infos, bins, Path(out_path))
    return []


def main():
    ap = argparse.ArgumentParser(description="중간 산출물 JSON(v0.2) → HWPX")
    ap.add_argument("json")
    ap.add_argument("out", nargs="?")
    ap.add_argument("--images", help="image.src 기준 폴더 (기본: JSON 파일 폴더)")
    ap.add_argument("--check", action="store_true", help="검사만")
    a = ap.parse_args()
    doc = json.loads(Path(a.json).read_text(encoding="utf-8"))
    errs = validate(doc)
    if not errs and not a.check:
        if not a.out:
            sys.exit("출력 파일을 지정하세요")
        errs = convert(Path(a.json), Path(a.out), Path(a.images) if a.images else None)
    if errs:
        print(f"오류 {len(errs)}개:")
        for e in errs:
            print("  " + e)
        sys.exit(1)
    print("검사 통과" if a.check else f"완료: {a.out}")


if __name__ == "__main__":
    main()
