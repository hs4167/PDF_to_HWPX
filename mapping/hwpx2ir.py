"""HWPX → 중간 산출물 JSON(스키마 v0.3) 역변환 (왕복 검증용)

정답 HWPX를 스키마로 옮겨 적고, ir2hwpx.py로 다시 HWPX를 만들어 평가하면 "스키마 + 매핑 도구로 표현할 수 있는 최대 점수"를 얻는다.
스키마로 표현할 수 없는 것은 버리고 그 종류와 개수를 손실 목록(losses)으로 남긴다.

사용법:
    python mapping/hwpx2ir.py 정답.hwpx 출력.json [--images 그림폴더] [--keep 0:12-0:57]

    --keep  남길 본문 문단 범위 "구역:시작-구역:끝" (section XML 번호와 그 안 최상위 문단 번호, 끝 포함).
            생략하면 문서 전체. roundtrip.py가 평가 쪽 범위를 넣어 줌

원칙:
    - 글자·문단 모양은 정답의 정의 번호마다 스타일 하나 (합치지 않음 → M4-b 묶음 유지)
    - 값은 정답 XML에서 그대로 읽어 스키마 단위(mm, pt, %)로 바꿈. 스키마에 없는 속성은 버리고 손실로 기록
"""
import argparse
import json
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path

from lxml import etree

NS = {
    "hp": "http://www.hancom.co.kr/hwpml/2011/paragraph",
    "hh": "http://www.hancom.co.kr/hwpml/2011/head",
    "hc": "http://www.hancom.co.kr/hwpml/2011/core",
    "hs": "http://www.hancom.co.kr/hwpml/2011/section",
    "opf": "http://www.idpf.org/2007/opf/",
}
HP, HH, HC = (f"{{{NS[k]}}}" for k in ("hp", "hh", "hc"))

BORDER_REV = {"NONE": "none", "SOLID": "solid", "DASH": "dash", "DOT": "dot", "DOUBLE": "double",
              "DOUBLE_SLIM": "double_slim", "THICK_THIN": "thick_thin", "THIN_THICK": "thin_thick"}
UNDERLINE_REV = {"SOLID": "solid", "DASH": "dash", "DOT": "dot", "WAVE": "wave", "DOUBLE": "double"}
ALIGN_REV = {"LEFT": "left", "CENTER": "center", "RIGHT": "right", "JUSTIFY": "justify",
             "DISTRIBUTE": "distribute", "DISTRIBUTE_SPACE": "distribute_space"}
WRAP_REV = {"TOP_AND_BOTTOM": "top_bottom", "SQUARE": "square", "IN_FRONT_OF_TEXT": "in_front",
            "BEHIND_TEXT": "behind"}
NUMFMT = {"DIGIT", "HANGUL_SYLLABLE", "CIRCLED_DIGIT", "ROMAN_SMALL", "ROMAN_CAPITAL", "LATIN_SMALL",
          "LATIN_CAPITAL"}
TAB_LEADER = {"NONE": "none", "DOT": "dot", "DASH": "dash", "SOLID": "solid"}
PAGE_POS = {"TOP_LEFT", "TOP_CENTER", "TOP_RIGHT", "BOTTOM_LEFT", "BOTTOM_CENTER", "BOTTOM_RIGHT"}
SKIP_CTRL = {"fieldBegin", "fieldEnd", "pageHiding", "newNum", "bookmark", "indexmark", "hiddenComment"}


def _template_defaults():
    """매핑 도구가 바탕으로 쓰는 빈 문서의 첫 글자·문단 모양 속성 (손실 판정 기준)"""
    with zipfile.ZipFile(Path(__file__).resolve().parent / "template" / "blank.hwpx") as z:
        h = etree.fromstring(z.read("Contents/header.xml"))
    return dict(next(h.iter(HH + "charPr")).attrib), dict(next(h.iter(HH + "paraPr")).attrib)


TEMPLATE_CHAR, TEMPLATE_PARA = _template_defaults()


def mm(hwpunit) -> float:
    return round(int(hwpunit) * 25.4 / 7200, 4)   # 4자리: 되돌릴 때 HWPUNIT이 정확히 같게 (2자리면 ±1~2 어긋남)


def local(tag) -> str:
    return etree.QName(tag).localname if isinstance(tag, str) else ""


def bw(width: str) -> float:
    """'0.12 mm' → 0.12"""
    try:
        return float(width.split()[0])
    except (ValueError, AttributeError, IndexError):
        return 0.12


class Reverse:
    def __init__(self, hwpx: Path, image_dir: Path):
        self.z = zipfile.ZipFile(hwpx)
        self.image_dir = image_dir
        self.losses = Counter()
        h = etree.fromstring(self.z.read("Contents/header.xml"))
        self.fonts = {}
        for ff in h.iter(HH + "fontface"):
            for f in ff.iter(HH + "font"):
                self.fonts[(ff.get("lang"), f.get("id"))] = f.get("face")
        self.char_pr = {e.get("id"): e for e in h.iter(HH + "charPr")}
        self.para_pr = {e.get("id"): e for e in h.iter(HH + "paraPr")}
        self.bfills = {e.get("id"): e for e in h.iter(HH + "borderFill")}
        self.tab_pr = {e.get("id"): e for e in h.iter(HH + "tabPr")}
        self.numberings = {e.get("id"): e for e in h.iter(HH + "numbering")}
        self.bullets = {e.get("id"): e for e in h.iter(HH + "bullet")}
        self.styles = {e.get("id"): e for e in h.iter(HH + "style")}
        hpf = self.z.read("Contents/content.hpf").decode("utf-8")
        self.bin_href = dict(re.findall(r'<opf:item id="([^"]+)" href="([^"]+)"', hpf))
        # 출력 스타일
        self.out_char, self.out_para, self.out_cell, self.out_shape, self.out_lists = {}, {}, {}, {}, {}
        self.named = set()
        self.page = None
        self.counters = Counter()

    # ------------------------------------------------------------------ 스타일
    def char_style(self, cid: str) -> str:
        sid = f"c{cid}"
        if sid in self.out_char:
            return sid
        cp = self.char_pr.get(cid)
        if cp is None:
            self.losses["없는 charPr 참조"] += 1
            cp = next(iter(self.char_pr.values()))
        ref = cp.find(HH + "fontRef")
        font = self.fonts.get(("HANGUL", ref.get("hangul")), "함초롬바탕")
        s = {"id": sid, "font": font, "size": int(cp.get("height", 1000)) / 100}
        fonts = {lang: self.fonts.get((lang.upper(), ref.get(lang))) for lang in
                 ("latin", "hanja", "japanese", "other", "symbol", "user")}
        fonts = {k: v for k, v in fonts.items() if v and v != font}
        if fonts:                                                # v0.3: 언어별 글꼴
            s["fonts"] = fonts
        if cp.get("textColor", "#000000").upper() != "#000000":
            s["color"] = cp.get("textColor").upper()
        if cp.find(HH + "bold") is not None:
            s["bold"] = True
        if cp.find(HH + "italic") is not None:
            s["italic"] = True
        ul = cp.find(HH + "underline")
        if ul is not None and ul.get("type", "NONE") != "NONE":
            s["underline"] = UNDERLINE_REV.get(ul.get("shape"), "solid")
            if ul.get("type") != "BOTTOM":
                self.losses[f"밑줄 위치 {ul.get('type')}"] += 1
        so = cp.find(HH + "strikeout")
        if so is not None and so.get("shape", "NONE") != "NONE":
            s["strike"] = True
        if cp.find(HH + "supscript") is not None:
            s["script"] = "super"
        elif cp.find(HH + "subscript") is not None:
            s["script"] = "sub"
        for tag, key, dflt in (("spacing", "spacing", "0"), ("ratio", "ratio", "100")):
            el = cp.find(HH + tag)
            if el is not None:
                if len(set(el.attrib.values())) > 1:
                    self.losses[f"글자 모양: 언어별 {tag} 다름"] += 1
                if el.get("hangul", dflt) != dflt:
                    s[key] = int(el.get("hangul"))
        for tag, dflt in (("relSz", "100"), ("offset", "0")):
            el = cp.find(HH + tag)
            if el is not None and any(v != dflt for v in el.attrib.values()):
                self.losses[f"글자 모양: {tag}"] += 1
        for k in ("useFontSpace", "useKerning", "symMark"):
            if cp.get(k) != TEMPLATE_CHAR.get(k):
                self.losses[f"글자 모양: {k}={cp.get(k)}"] += 1
        if cp.get("shadeColor", "none") not in ("none", "#FFFFFF"):
            s["shade"] = cp.get("shadeColor").upper()
        for tag in ("outline", "shadow", "emboss", "engrave"):
            el = cp.find(HH + tag)
            if el is not None and el.get("type", "NONE") != "NONE":
                self.losses[f"글자 모양: {tag}"] += 1
        self.out_char[sid] = s
        return sid

    def list_style(self, kind: str, rid: str) -> str:
        lid = f"{kind}{rid}"
        if lid in self.out_lists:
            return lid
        if kind == "num":
            n = self.numberings.get(rid)
            levels = []
            for ph in (n.findall(HH + "paraHead") if n is not None else []):
                fmt = (ph.text or "").replace("^:", "^10")
                nf = ph.get("numFormat", "DIGIT")
                if nf not in NUMFMT:
                    self.losses[f"번호 모양 {nf}"] += 1
                    nf = "DIGIT"
                levels.append({"format": fmt, "numFormat": nf.lower(), "start": int(ph.get("start", 1))})
            self.out_lists[lid] = {"id": lid, "type": "number", "levels": levels[:10]}
        else:
            b = self.bullets.get(rid)
            self.out_lists[lid] = {"id": lid, "type": "bullet", "bullet": b.get("char", "●") if b is not None else "●"}
        return lid

    def para_style(self, pid: str, style_id: str) -> str:
        sid = f"p{pid}_s{style_id}"
        if sid in self.out_para:
            return sid
        pp = self.para_pr.get(pid)
        if pp is None:
            self.losses["없는 paraPr 참조"] += 1
            pp = next(iter(self.para_pr.values()))
        al = pp.find(HH + "align")
        s = {"id": sid, "align": ALIGN_REV.get(al.get("horizontal") if al is not None else "JUSTIFY", "justify")}
        if al is not None and al.get("vertical", "BASELINE") != "BASELINE":
            self.losses["문단 모양: 세로 정렬"] += 1
        st = self.styles.get(style_id)
        if st is not None and st.get("name") and st.get("name") not in self.named:
            self.named.add(st.get("name"))
            s["name"] = st.get("name")
            s["charStyle"] = self.char_style(st.get("charPrIDRef"))
        case = pp.find(f".//{HP}case")
        case = pp if case is None else case
        m = case.find(HH + "margin")
        if m is not None:
            for tag, key, conv in (("intent", "indentFirst", mm), ("left", "indentLeft", mm), ("right", "indentRight", mm),
                                   ("prev", "spaceBefore", lambda v: int(v) / 100), ("next", "spaceAfter", lambda v: int(v) / 100)):
                el = m.find(HC + tag)
                if el is not None and el.get("value", "0") != "0":
                    s[key] = conv(el.get("value"))
        ls = case.find(HH + "lineSpacing")
        if ls is not None:
            t = ls.get("type", "PERCENT")
            if t == "FIXED":
                s["lineSpacing"] = {"type": "fixed", "value": int(ls.get("value")) / 100}
            else:
                if t != "PERCENT":
                    self.losses[f"줄 간격 종류 {t} (비율로 바꿈)"] += 1
                s["lineSpacing"] = {"type": "percent", "value": int(ls.get("value", 160))}
        hd = pp.find(HH + "heading")
        if hd is not None and hd.get("type", "NONE") != "NONE":
            t = hd.get("type")
            h = {"type": t.lower(), "level": int(hd.get("level", 0)) + 1}
            if t == "NUMBER":
                h["list"] = self.list_style("num", hd.get("idRef"))
            elif t == "BULLET":
                h["list"] = self.list_style("bul", hd.get("idRef"))
            s["heading"] = h
        tid = pp.get("tabPrIDRef", "0")
        tp = self.tab_pr.get(tid)
        if tp is not None:
            stops = []
            for ti in tp.iter(HH + "tabItem"):
                if ti.getparent() is not None and local(ti.getparent().tag) == "default":
                    continue
                pos = int(ti.get("pos"))
                if ti.get("unit") != "HWPUNIT" and local(ti.getparent().tag) != "case":
                    pos //= 2
                leader = TAB_LEADER.get(ti.get("leader", "NONE"))
                if leader is None:
                    self.losses[f"탭 채움 {ti.get('leader')}"] += 1
                    leader = "none"
                stops.append({"pos": mm(pos), "type": ti.get("type", "LEFT").lower(), "leader": leader})
            if stops:
                s["tabStops"] = stops
            if tp.get("autoTabLeft") == "1" or tp.get("autoTabRight") == "1":
                self.losses["탭: 자동 탭"] += 1
        bs = pp.find(HH + "breakSetting")
        if bs is not None:
            if bs.get("breakNonLatinWord") == "BREAK_WORD":
                s["keepWord"] = False
            for k in ("widowOrphan", "keepWithNext", "keepLines", "pageBreakBefore"):
                if bs.get(k, "0") != "0":
                    self.losses[f"문단 모양: {k}"] += 1
        for k in ("condense", "snapToGrid", "fontLineHeight", "suppressLineNumbers"):
            if pp.get(k) != TEMPLATE_PARA.get(k):              # 매핑 도구는 빈 문서의 기본값을 씀
                self.losses[f"문단 모양: {k}={pp.get(k)}"] += 1
        bd = pp.find(HH + "border")
        if bd is not None and bd.get("borderFillIDRef", "1") not in ("0", "1", "2"):
            self.losses["문단 테두리·배경"] += 1
        self.out_para[sid] = s
        return sid

    def border(self, el):
        if el is None:
            return None
        t = el.get("type", "SOLID")
        b = {"type": BORDER_REV.get(t, "solid")}
        if t not in BORDER_REV:
            self.losses[f"선 종류 {t}"] += 1
        if t != "NONE":
            b["width"] = bw(el.get("width"))
            if el.get("color", "#000000").upper() != "#000000":
                b["color"] = el.get("color").upper()
        return b

    def fill_of(self, el):
        wb = el.find(f".//{HC}winBrush") if el is not None else None
        if el is not None and (el.find(f".//{HC}gradation") is not None or el.find(f".//{HC}imgBrush") is not None):
            self.losses["채우기: 그러데이션·그림"] += 1
        if wb is not None and wb.get("faceColor", "none") not in ("none",) and wb.get("alpha", "0") != "255":
            return wb.get("faceColor").upper()
        return None

    def cell_style(self, bf_id: str, valign: str, pad) -> str:
        sig = (bf_id, valign, pad)
        for k, s in self.out_cell.items():
            if s["_sig"] == sig:
                return k
        key = f"cell{bf_id}_{valign.lower()}_{len(self.out_cell)}"
        bf = self.bfills.get(bf_id)
        s = {"id": key, "_sig": sig, "vAlign": valign.lower()}
        if bf is not None:
            for tag, side in (("leftBorder", "left"), ("rightBorder", "right"), ("topBorder", "top"), ("bottomBorder", "bottom")):
                s[side] = self.border(bf.find(HH + tag))
            fill = self.fill_of(bf)
            if fill:
                s["fill"] = fill
            for tag in ("slash", "backSlash"):
                el = bf.find(HH + tag)
                if el is not None and el.get("type", "NONE") != "NONE":
                    self.losses["칸 대각선"] += 1
        if pad:
            s["padding"] = dict(zip(("left", "right", "top", "bottom"), pad))
        self.out_cell[key] = s
        return key

    def shape_style(self, obj) -> str:
        ls = obj.find(HP + "lineShape")
        line = None
        if ls is not None:
            t = ls.get("style", "SOLID")
            line = {"type": BORDER_REV.get(t, "solid"), "width": mm(ls.get("width", 0)) if t != "NONE" else 0,
                    "color": ls.get("color", "#000000").upper()}
            ends = {"NORMAL": "none", "ARROW": "arrow", "SPEAR": "spear", "CONCAVE_ARROW": "concave_arrow",
                    "EMPTY_DIAMOND": "diamond", "FILLED_DIAMOND": "diamond", "EMPTY_CIRCLE": "circle",
                    "FILLED_CIRCLE": "circle", "EMPTY_BOX": "box", "FILLED_BOX": "box"}
            sizes = {"SMALL": "small", "MEDIUM": "medium", "LARGE": "large"}
            for key, attr in (("head", "headStyle"), ("tail", "tailStyle")):
                v = ends.get(ls.get(attr, "NORMAL"), "none")
                if v != "none":
                    line[key] = v
            for key, attr in (("headSize", "headSz"), ("tailSize", "tailSz")):
                v = sizes.get(ls.get(attr, "MEDIUM_MEDIUM").split("_")[0], "medium")
                if v != "medium":
                    line[key] = v
            if ls.get("endCap", "FLAT") == "ROUND":
                line["cap"] = "round"
            if t not in BORDER_REV:
                self.losses[f"선 종류 {t}"] += 1
            if line["width"] <= 0 and t != "NONE":
                line["width"] = 0.1
        fill = self.fill_of(obj.find(HC + "fillBrush"))
        key = json.dumps([line, fill], sort_keys=True)
        for sid, s in self.out_shape.items():
            if s["_key"] == key:
                return sid
        sid = f"shape{len(self.out_shape)}"
        s = {"id": sid, "_key": key}
        if line:
            s["line"] = line
        if fill:
            s["fill"] = fill
        if obj.find(HP + "shadow") is not None and obj.find(HP + "shadow").get("type", "NONE") != "NONE":
            self.losses["도형 그림자"] += 1
        self.out_shape[sid] = s
        return sid

    # ------------------------------------------------------------------ 배치
    def placement(self, obj, w_mm: float, h_mm: float) -> dict:
        pos = obj.find(HP + "pos")
        if pos is None or pos.get("treatAsChar") == "1":
            return {"mode": "inline"}
        pg = self.page
        mg = pg["margin"]
        vr, hr = pos.get("vertRelTo"), pos.get("horzRelTo")
        x, y = mm(pos.get("horzOffset", 0)), mm(pos.get("vertOffset", 0))

        def along(off, align, size, span):
            if align in ("CENTER",):
                return (span - size) / 2 + off
            if align in ("RIGHT", "BOTTOM", "OUTSIDE"):
                return span - size - off
            return off

        body_w = pg["width"] - mg["left"] - mg["right"]
        body_h = pg["height"] - mg["top"] - mg["bottom"] - mg["header"] - mg["footer"]
        # 가로: 종이 기준 x 와 단(본문) 기준 x 둘 다 구함
        if hr == "PAPER":
            xp = along(x, pos.get("horzAlign"), w_mm, pg["width"])
            xc = xp - mg["left"]
        else:                                       # PAGE·COLUMN·PARA → 본문 왼쪽 기준으로 봄 (PARA의 문단 여백은 무시)
            if hr == "PARA":
                self.losses["배치: 가로 기준 문단 (단 기준으로 바꿈)"] += 1
            xc = along(x, pos.get("horzAlign"), w_mm, body_w)
            xp = xc + mg["left"]
        if pos.get("horzAlign", "LEFT") != "LEFT" or pos.get("vertAlign", "TOP") != "TOP":
            self.losses["배치: 정렬 기준(가운데·오른쪽 등)을 오프셋으로 바꿈"] += 1
        wrap = WRAP_REV.get(obj.get("textWrap"), "top_bottom")
        if vr in ("PAPER", "PAGE"):
            if vr == "PAPER":
                yp = along(y, pos.get("vertAlign"), h_mm, pg["height"])
            else:
                yp = along(y, pos.get("vertAlign"), h_mm, body_h) + mg["top"] + mg["header"]
                self.losses["배치: 세로 기준 쪽(종이 기준으로 바꿈)"] += 1
            return {"mode": "fixed", "relTo": "paper", "x": round(xp, 2), "y": round(yp, 2), "wrap": wrap}
        if hr == "PAPER":
            self.losses["배치: 세로 문단·가로 종이 기준 (단 기준으로 바꿈)"] += 1
        return {"mode": "flow", "x": round(xc, 2), "y": round(y, 2), "wrap": wrap}

    # ------------------------------------------------------------------ 본문
    def paragraphs(self, parent, in_note=False) -> list:
        return [self.paragraph(p, in_note) for p in parent if local(p.tag) == "p"]

    def sublist_paras(self, obj, in_note=False) -> list:
        sl = obj.find(HP + "subList")
        return self.paragraphs(sl, in_note) if sl is not None else []

    def paragraph(self, p, in_note=False, ctl=None) -> dict:
        out = {"paraStyle": self.para_style(p.get("paraPrIDRef", "0"), p.get("styleIDRef", "0")), "items": []}
        if p.get("pageBreak") == "1":
            out["pageBreakBefore"] = True
        if p.get("columnBreak") == "1":
            out["columnBreakBefore"] = True
        items = out["items"]
        first_run = True
        for run in p:
            if local(run.tag) != "run":
                continue
            cs = self.char_style(run.get("charPrIDRef", "0"))
            for ch in run:
                name = local(ch.tag)
                if name == "secPr":
                    continue
                if name == "t":
                    self.text(ch, cs, items)
                elif name == "ctrl":
                    self.ctrl(ch, cs, items, in_note and first_run, ctl)
                elif name in ("tbl", "pic", "equation", "rect", "ellipse", "line", "polygon", "container"):
                    it = self.obj(ch, cs)
                    if isinstance(it, list):
                        items += it
                    elif it:
                        items.append(it)
                else:
                    self.losses[f"개체 {name} (범위 밖)"] += 1
            first_run = False
        # 같은 글자 모양의 글자 조각 합치기
        merged = []
        for it in items:
            if merged and "text" in it and "text" in merged[-1] and it["charStyle"] == merged[-1]["charStyle"] \
                    and it.get("highlight") == merged[-1].get("highlight"):
                merged[-1]["text"] += it["text"]
            else:
                merged.append(it)
        out["items"] = merged
        return out

    def text(self, t, cs, items):
        hl = None

        def add(s):
            if s:
                it = {"text": s, "charStyle": cs}
                if hl:
                    it["highlight"] = hl
                items.append(it)
        add(t.text)
        for sub in t:
            n = local(sub.tag)
            if n == "lineBreak":
                items.append({"control": "lineBreak"})
            elif n == "tab":
                items.append({"control": "tab"})
            elif n == "fwSpace":
                items.append({"control": "fixedSpace"})
            elif n == "nbSpace":
                add(" ")
                self.losses["묶음 빈칸 → 빈칸"] += 1
            elif n == "markpenBegin":
                hl = sub.get("color", "#FFFF00").upper()
            elif n == "markpenEnd":
                hl = None
            else:
                self.losses[f"글자 안 요소 {n}"] += 1
            add(sub.tail)

    def ctrl(self, c, cs, items, note_head, ctl):
        for el in c:
            n = local(el.tag)
            if n == "autoNum":
                if el.get("numType") in ("FOOTNOTE", "ENDNOTE") and note_head:
                    continue                                    # 매핑 도구가 각주 첫 문단에 다시 넣음
                if el.get("numType") == "PAGE":
                    self.losses["쪽 번호 자동 번호(글자 안)"] += 1
                    continue
                items.append({"control": "autoNumber"})
            elif n in ("footNote", "endNote"):
                items.append({"note": "footnote" if n == "footNote" else "endnote",
                              "paragraphs": self.sublist_paras(el, in_note=True)})
            elif n in ("header", "footer"):
                if ctl is not None:
                    ctl.append((n, el))
            elif n == "pageNum":
                if ctl is not None:
                    ctl.append((n, el))
            elif n == "colPr":
                if ctl is not None:
                    ctl.append((n, el))
            elif n in SKIP_CTRL:
                self.losses[f"컨트롤 {n}"] += 1
            else:
                self.losses[f"컨트롤 {n} (모름)"] += 1

    def caption(self, obj):
        cap = obj.find(HP + "caption")
        if cap is None:
            return None
        return {"side": cap.get("side", "BOTTOM").lower(), "paragraphs": self.sublist_paras(cap)}

    def scale(self, o):
        """원래 크기(orgSz) → 화면 크기(curSz, 없으면 sz) 배율"""
        org, cur, sz = o.find(HP + "orgSz"), o.find(HP + "curSz"), o.find(HP + "sz")
        ow, oh = (int(org.get("width")), int(org.get("height"))) if org is not None else (0, 0)
        cw, ch = (int(cur.get("width")), int(cur.get("height"))) if cur is not None else (0, 0)
        if sz is not None:
            cw, ch = cw or int(sz.get("width")), ch or int(sz.get("height"))
        return (cw / ow if ow and cw else 1.0), (ch / oh if oh and ch else 1.0)

    def disp_size(self, o):
        """화면 크기 (mm): sz → curSz → orgSz 순"""
        for tag in ("sz", "curSz", "orgSz"):
            el = o.find(HP + tag)
            if el is not None and int(el.get("width", 0)) + int(el.get("height", 0)) > 0:
                return mm(el.get("width")), mm(el.get("height"))
        return 0.0, 0.0

    def obj(self, o, cs, pl=None):
        """개체 하나 → 조각. pl을 주면 그 배치를 씀 (묶음 개체를 풀 때 안쪽 도형)"""
        n = local(o.tag)
        w, h = self.disp_size(o)
        if n == "equation":
            sc = o.find(HP + "script")
            sz = o.find(HP + "sz")
            it = {"equation": (sc.text or "") if sc is not None else "", "charStyle": cs}
            if sz is not None:                                   # v0.3: 수식 크기·기준선
                it["width"], it["height"] = mm(sz.get("width")), mm(sz.get("height"))
            if o.get("baseLine"):
                it["baseline"] = int(o.get("baseLine"))
            return it
        if n == "tbl":
            return {"table": self.table(o, w, h)}
        if n == "pic":
            im = self.picture(o, w, h)
            if pl:
                im["placement"] = pl
            return {"image": im}
        if n == "container":
            return self.container(o, cs, pl)
        pl = pl or self.placement(o, w, h)
        sx, sy = self.scale(o)
        if n in ("rect", "ellipse", "polygon"):
            dt = o.find(HP + "drawText")
            pts = None
            if n == "polygon":
                ox, oy = pl.get("x", 0), pl.get("y", 0)
                if pl["mode"] == "flow":
                    ox += self.page["margin"]["left"]
                    self.losses["다각형: 문단 기준 위치 (종이 기준으로 근사)"] += 1
                pts = [[round(ox + mm(int(q.get("x")) * sx), 4), round(oy + mm(int(q.get("y")) * sy), 4)]
                       for q in o.findall(HC + "pt")]
                if len(pts) > 1 and pts[0] == pts[-1]:
                    pts = pts[:-1]
            if dt is not None:
                tm = dt.find(HP + "textMargin")
                sl = dt.find(HP + "subList")
                tb = {"width": w, "height": h, "placement": pl, "shapeStyle": self.shape_style(o),
                      "vAlign": (sl.get("vertAlign", "CENTER") if sl is not None else "CENTER").lower(),
                      "paragraphs": self.paragraphs(sl) if sl is not None else []}
                if n != "rect":
                    tb["kind"] = n
                if pts:
                    tb["points"] = pts
                if tm is not None:
                    tb["padding"] = mm(tm.get("left", 283))
                if n == "rect" and o.get("ratio", "0") != "0":
                    tb["round"] = int(o.get("ratio"))
                return {"textbox": tb}
            sh = {"kind": n, "placement": pl, "width": w, "height": h, "shapeStyle": self.shape_style(o)}
            if pts:
                sh["points"] = pts
            if n == "rect" and o.get("ratio", "0") != "0":
                sh["round"] = int(o.get("ratio"))
            return {"shape": sh}
        if n == "line":
            sp, ep = o.find(HC + "startPt"), o.find(HC + "endPt")
            bx, by = pl.get("x", 0), pl.get("y", 0)
            if pl["mode"] == "flow":
                bx += self.page["margin"]["left"]
                self.losses["선: 문단 기준 위치 (종이 기준으로 근사)"] += 1
            # 시작점·끝점은 원래 크기 좌표 → 화면 배율을 곱함 (안 곱하면 선이 점처럼 작아짐)
            start = [round(bx + mm(int(sp.get("x", 0)) * sx), 4), round(by + mm(int(sp.get("y", 0)) * sy), 4)]
            end = [round(bx + mm(int(ep.get("x", 0)) * sx), 4), round(by + mm(int(ep.get("y", 0)) * sy), 4)]
            return {"shape": {"kind": "line", "placement": {**pl, "mode": "fixed"}, "start": start, "end": end,
                              "shapeStyle": self.shape_style(o)}}
        self.losses[f"개체 {n} (범위 밖)"] += 1
        return None

    def container(self, o, cs, pl=None):
        """묶음 개체: 스키마에 묶음이 없으므로 안쪽 도형을 각각 풀어 놓는다 (위치 = 묶음 위치 + 안쪽 위치 × 묶음 배율)"""
        w, h = self.disp_size(o)
        base = pl or self.placement(o, w, h)
        if base["mode"] == "inline":
            self.losses["묶음 개체: 글자처럼 취급 → 문단 기준으로 풂"] += 1
            base = {"mode": "flow", "x": 0, "y": 0, "wrap": "top_bottom"}
        self.losses["묶음 개체를 풂 (묶음 정보 없음)"] += 1
        sx, sy = self.scale(o)
        items = []
        for ch in o:
            n = local(ch.tag)
            if n not in ("rect", "ellipse", "polygon", "line", "pic", "container"):
                continue
            off = ch.find(HP + "offset")
            dx = int(off.get("x", 0)) if off is not None else 0
            dy = int(off.get("y", 0)) if off is not None else 0
            dx = dx - (1 << 32) if dx >= 1 << 31 else dx        # 음수가 부호 없는 정수로 저장됨
            dy = dy - (1 << 32) if dy >= 1 << 31 else dy
            cpl = {**base, "x": round(base.get("x", 0) + mm(dx * sx), 4), "y": round(base.get("y", 0) + mm(dy * sy), 4)}
            it = self.obj(ch, cs, cpl)
            items += it if isinstance(it, list) else ([it] if it else [])
        return items

    def table(self, t, w, h):
        cells = []
        for tr in t.findall(HP + "tr"):
            for tc in tr.findall(HP + "tc"):
                a, s, z = tc.find(HP + "cellAddr"), tc.find(HP + "cellSpan"), tc.find(HP + "cellSz")
                cells.append((int(a.get("rowAddr")), int(a.get("colAddr")), int(s.get("rowSpan")), int(s.get("colSpan")),
                              int(z.get("width")), int(z.get("height")), tc))
        nr, nc = int(t.get("rowCnt")), int(t.get("colCnt"))

        def solve(n, key):        # key: (시작, 걸친 수, 크기)
            vals = [None] * n
            spans = [key(c) for c in cells]
            for _ in range(n + 1):
                for st, k, size in spans:
                    unknown = [i for i in range(st, st + k) if i < n and vals[i] is None]
                    if len(unknown) == 1:
                        vals[unknown[0]] = size - sum(vals[i] for i in range(st, st + k) if i < n and vals[i] is not None)
            for st, k, size in spans:                               # 남은 것은 나눠 줌
                unknown = [i for i in range(st, st + k) if i < n and vals[i] is None]
                for i in unknown:
                    vals[i] = (size - sum(vals[j] or 0 for j in range(st, st + k) if j < n and j not in unknown)) // len(unknown)
            return [mm(max(v or 0, 0)) for v in vals]

        cols = solve(nc, lambda c: (c[1], c[3], c[4]))
        rows_h = solve(nr, lambda c: (c[0], c[2], c[5]))
        rows = [{"cells": []} for _ in range(nr)]
        for r, c, rs, cs_, cw, chh, tc in sorted(cells, key=lambda x: (x[0], x[1])):
            sl = tc.find(HP + "subList")
            pad = None
            if tc.get("hasMargin") == "1":
                m = tc.find(HP + "cellMargin")
                pad = (mm(m.get("left")), mm(m.get("right")), mm(m.get("top")), mm(m.get("bottom")))
            cell = {"cellStyle": self.cell_style(tc.get("borderFillIDRef"), sl.get("vertAlign", "CENTER") if sl is not None else "CENTER", pad),
                    "paragraphs": self.paragraphs(sl) if sl is not None else []}
            if rs > 1:
                cell["rowSpan"] = rs
            if cs_ > 1:
                cell["colSpan"] = cs_
            rows[r]["cells"].append(cell)
        tb = {"colWidths": cols, "rowHeights": rows_h, "rows": rows, "placement": self.placement(t, w, h)}
        cap = self.caption(t)
        if cap:
            tb["caption"] = cap
        if t.get("cellSpacing", "0") != "0":
            self.losses["표: 칸 간격"] += 1
        im = t.find(HP + "inMargin")
        if im is not None and (im.get("left"), im.get("top")) != ("510", "141"):
            self.losses["표: 기본 칸 여백(inMargin) 다름"] += 1
        return tb

    def picture(self, o, w, h):
        img = o.find(HC + "img")
        ref = img.get("binaryItemIDRef") if img is not None else None
        href = self.bin_href.get(ref)
        im = {"width": w, "height": h, "placement": self.placement(o, w, h)}
        if href and href in self.z.namelist():
            self.image_dir.mkdir(parents=True, exist_ok=True)
            name = Path(href).name
            (self.image_dir / name).write_bytes(self.z.read(href))
            im["src"] = f"{self.image_dir.name}/{name}"
        else:
            self.losses["그림 파일 없음"] += 1
            im["src"] = "missing.png"
        clip, dim = o.find(HP + "imgClip"), o.find(HP + "imgDim")
        if clip is not None and dim is not None and int(dim.get("dimwidth", 0)) and int(dim.get("dimheight", 0)):
            dw, dh = int(dim.get("dimwidth")), int(dim.get("dimheight"))
            crop = {"left": int(clip.get("left")) / dw, "right": 1 - int(clip.get("right")) / dw,
                    "top": int(clip.get("top")) / dh, "bottom": 1 - int(clip.get("bottom")) / dh}
            crop = {k: round(v, 4) for k, v in crop.items() if abs(v) > 0.002}
            if crop:
                im["crop"] = crop
        cap = self.caption(o)
        if cap:
            im["caption"] = cap
        if img is not None and (img.get("bright", "0") != "0" or img.get("contrast", "0") != "0" or img.get("effect") != "REAL_PIC"):
            self.losses["그림 효과(밝기·대비·흑백)"] += 1
        return im

    # ------------------------------------------------------------------ 문서
    def convert(self, keep=None, page_start=None) -> dict:
        names = sorted((n for n in self.z.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n)),
                       key=lambda n: int(re.findall(r"\d+", n)[0]))
        roots = [etree.fromstring(self.z.read(n)) for n in names]
        # 용지·여백: 첫 구역의 secPr
        sp = roots[0].find(f".//{HP}secPr")
        pp = sp.find(HP + "pagePr")
        mg = pp.find(HP + "margin")
        self.page = {"width": mm(pp.get("width")), "height": mm(pp.get("height")),
                     "margin": {k: mm(mg.get(k, 0)) for k in ("top", "bottom", "left", "right", "header", "footer", "gutter")}}
        if pp.get("landscape") == "NARROWLY":
            self.page["landscape"] = True
        if len(roots) > 1:
            self.losses[f"구역(section XML) {len(roots)}개 → 하나로 합침"] += 1

        # 남길 최상위 문단 (구역 번호, 문단 번호)
        tops = [(si, pi, p) for si, r in enumerate(roots) for pi, p in enumerate(c for c in r if local(c.tag) == "p")]
        if keep:
            (s0, p0), (s1, p1) = keep
            lo = next(i for i, (si, pi, _) in enumerate(tops) if (si, pi) >= (s0, p0))
            hi = max(i for i, (si, pi, _) in enumerate(tops) if (si, pi) <= (s1, p1))
        else:
            lo, hi = 0, len(tops) - 1

        # 범위 앞 문단의 컨트롤(머리말·쪽 번호·단)은 계속 적용되므로 모음
        ctl = []
        for _, _, p in tops[:lo]:
            for c in p.iter(HP + "ctrl"):
                for el in c:
                    if local(el.tag) in ("header", "footer", "pageNum", "colPr"):
                        ctl.append((local(el.tag), el))
        pre = list(ctl)
        # 시작 번호 (v0.3): 범위 앞의 각주·미주 수 + 1, 쪽 번호는 호출한 쪽이 알려 줌 (평가 쪽 번호)
        startnums = {}
        for key, tag, pr in (("footnote", "footNote", "footNotePr"), ("endnote", "endNote", "endNotePr")):
            num = sp.find(f"{HP}{pr}/{HP}numbering")
            base = int(num.get("newNum", 1)) if num is not None else 1      # 문서에 저장된 시작 번호
            k = base + sum(1 for _, _, p in tops[:lo] for _ in p.iter(HP + tag))
            if k > 1:
                startnums[key] = k
        sn = sp.find(HP + "startNum")
        page_start = page_start or (int(sn.get("page", 0)) if sn is not None else 0)
        if page_start and page_start > 1:
            startnums["page"] = page_start

        sections = []
        cur = None
        page_no = 1
        headers, footers, page_number = {}, {}, None
        for i in range(lo, hi + 1):
            _, _, p = tops[i]
            mine = []
            para = self.paragraph(p, ctl=mine)
            if para.get("pageBreakBefore") and i > lo:
                page_no += 1
            cols = [el for n, el in mine if n == "colPr"]
            if cur is None or (cols and i > lo):
                base = cols[-1] if cols else next((el for n, el in reversed(pre) if n == "colPr"), None)
                cur = {"columns": self.columns(base), "paragraphs": []}
                sections.append(cur)
            cur["paragraphs"].append(para)
            for n, el in (pre if i == lo else []) + mine:
                start = 1 if (i == lo and (n, el) in pre) else page_no
                if n in ("header", "footer"):
                    tgt = headers if n == "header" else footers
                    tgt[el.get("applyPageType", "BOTH")] = {"apply": el.get("applyPageType", "BOTH").lower(), "startPage": start,
                                                           "paragraphs": self.sublist_paras(el)}
                elif n == "pageNum":
                    pos = el.get("pos", "BOTTOM_CENTER")
                    if pos in PAGE_POS:
                        page_number = {"position": pos.lower().replace("_", "-")}
                        if el.get("sideChar"):
                            page_number["side"] = el.get("sideChar")
                    elif pos != "NONE":
                        self.losses[f"쪽 번호 위치 {pos}"] += 1
        doc = {"version": "0.3", "page": self.page,
               "styles": {"char": list(self.out_char.values()), "para": list(self.out_para.values())},
               "sections": sections}
        if self.out_cell:
            doc["styles"]["cell"] = [{k: v for k, v in s.items() if k != "_sig"} for s in self.out_cell.values()]
        if self.out_lists:
            doc["styles"]["lists"] = list(self.out_lists.values())
        if self.out_shape:
            doc["styles"]["shape"] = [{k: v for k, v in s.items() if k != "_key"} for s in self.out_shape.values()]
        if headers:
            doc["headers"] = list(headers.values())
        if footers:
            doc["footers"] = list(footers.values())
        if page_number:
            doc["pageNumber"] = page_number
        if startnums:
            doc["startNumbers"] = startnums
        return doc

    def columns(self, cp) -> dict:
        if cp is None:
            return {"count": 1}
        c = {"count": int(cp.get("colCount", 1))}
        if c["count"] > 1:
            c["gap"] = mm(cp.get("sameGap", 0))
            if cp.get("sameSz", "1") != "1":
                self.losses["단 너비가 다름"] += 1
        ln = cp.find(HP + "colLine")
        if ln is not None and ln.get("type", "NONE") != "NONE":
            c["line"] = self.border(ln)
        return c


def parse_keep(s):
    if not s:
        return None
    a, b = s.split("-")
    return tuple(tuple(int(v) for v in x.split(":")) for x in (a, b))


def hwpx_to_ir(hwpx: Path, out: Path, image_dir: Path = None, keep=None, page_start=None) -> dict:
    """역변환해 out에 쓰고 손실 목록을 돌려줌"""
    out = Path(out)
    image_dir = Path(image_dir) if image_dir else out.parent / f"{out.stem}_images"
    rv = Reverse(Path(hwpx), image_dir)
    doc = rv.convert(keep, page_start)
    doc["source"] = {"pdf": Path(hwpx).name, "extractor": "hwpx2ir (정답 HWPX 역변환, 왕복 검증용)"}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return dict(rv.losses)


def main():
    ap = argparse.ArgumentParser(description="HWPX → 중간 산출물 JSON(v0.2) 역변환")
    ap.add_argument("hwpx")
    ap.add_argument("out")
    ap.add_argument("--images", help="그림을 꺼내 둘 폴더 (기본: 출력파일이름_images)")
    ap.add_argument("--keep", help='남길 본문 문단 범위 "구역:시작-구역:끝"')
    ap.add_argument("--page-start", type=int, help="첫 쪽 번호 (평가 쪽만 남길 때)")
    a = ap.parse_args()
    losses = hwpx_to_ir(Path(a.hwpx), Path(a.out), Path(a.images) if a.images else None, parse_keep(a.keep), a.page_start)
    print(f"완료: {a.out}")
    if losses:
        print("손실 (스키마로 표현하지 못한 것):")
        for k, v in sorted(losses.items(), key=lambda x: -x[1]):
            print(f"  {v:5}  {k}")


if __name__ == "__main__":
    main()
