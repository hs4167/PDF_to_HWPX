"""[B안] 중간 산출물 JSON(Plan.md v0.1) → 유효한 HWPX(OWPML) 결정론적 매핑기

LLM이 XML 문법이나 5자리 HWPUNIT 좌표를 직접 생성하지 않고,
mm/pt 단위의 구조화된 JSON만 생성하면 이 모듈이:
  1. header.xml에 fontfaces / charProperties / paraProperties / borderFills를 정확히 등록
  2. LaTeX 스타일 수식을 한글 수식 문법(over, sqrt, SUM, INF, LEQ 등)으로 정규화
  3. 표(colWidths, rowSpan/colSpan, colAddr/rowAddr), 글상자(drawText), 도형(line/rect), 그림(pic) 생성
  4. flow / inline / fixed(PAPER 기준 bbox) 배치를 정확한 HWPUNIT(× 283.4645669)으로 변환
  5. tools/pack_hwpx.py로 한글 2024에서 100% 열리는 HWPX(M0=1) 패키징
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from lxml import etree

from equation_engine import (
    attach_measured_equation_sizes,
    estimate_equation_size_hu,
    normalize_hwp_equation,
)
from hwpx_packager import (
    BASE_TEMPLATE_HWPX,
    XML_DECL,
    _fix_header_counts,
    _local,
    _register_figures_in_manifest,
    clean_font_name,
    load_base_xml_parts,
    pack_hwpx_dir,
)

STD_LINE_SPACINGS = (100, 110, 115, 120, 125, 130, 135, 140, 145, 150, 160, 170, 180, 200)


def _snap_line_spacing(val: float | int) -> int:
    v = float(val)
    return min(STD_LINE_SPACINGS, key=lambda s: abs(s - v))

MM_TO_HWPUNIT = 283.4645669
HP_NS = "http://www.hancom.co.kr/hwpml/2011/paragraph"
HC_NS = "http://www.hancom.co.kr/hwpml/2011/core"
HH_NS = "http://www.hancom.co.kr/hwpml/2011/head"
HS_NS = "http://www.hancom.co.kr/hwpml/2011/section"
HP = f"{{{HP_NS}}}"
HC = f"{{{HC_NS}}}"
HH = f"{{{HH_NS}}}"


def mm_to_hu(mm: float | int | None, default: int = 0) -> int:
    if mm is None:
        return default
    return max(0, int(round(float(mm) * MM_TO_HWPUNIT)))


def extract_json_any(llm_text: str) -> dict[str, Any]:
    """LLM 응답에서 <reasoning> 제거 후 임의 JSON 객체 파싱 (Pass1 골격 / ReAct 패치 공용)."""
    cleaned = re.sub(r"<reasoning>.*?</reasoning>", "", llm_text, flags=re.DOTALL | re.IGNORECASE).strip()
    m = re.search(r"```(?:json)?\s*\n(.*?)\n```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    raw_json = m.group(1).strip() if m else cleaned
    first_brace = raw_json.find("{")
    last_brace = raw_json.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        raw_json = raw_json[first_brace : last_brace + 1]
    data = json.loads(raw_json)
    if not isinstance(data, dict):
        raise ValueError("JSON 루트가 객체(dict)가 아닙니다.")
    return data


def extract_json_block(llm_text: str) -> dict[str, Any]:
    """LLM 응답에서 <reasoning> 제거 후 본문 JSON(sections 필수) 파싱."""
    data = extract_json_any(llm_text)
    if "sections" not in data:
        raise ValueError("JSON에 필수 키 'sections'가 없습니다.")
    return data


def latex_to_hwp_eqn(expr: str) -> str:
    """equation_engine.normalize_hwp_equation으로 위임."""
    return normalize_hwp_equation(expr)


class _IdGen:
    def __init__(self, start: int = 1000001):
        self.cur = start

    def next_id(self) -> int:
        self.cur += 2
        return self.cur


def _build_header_from_json(doc: dict[str, Any]) -> tuple[bytes, dict[str, str], dict[str, str]]:
    """중간 JSON의 styles(char, para)를 header.xml에 등록하고 ID 매핑 반환."""
    base_header_str, _ = load_base_xml_parts()
    h_root = etree.fromstring(base_header_str.encode("utf-8"))

    # 1) fontfaces 준비
    fontfaces = [el for el in h_root.iter() if _local(el.tag) == "fontface"]
    font_name_to_id: dict[str, str] = {}
    template_font = None
    next_fid = 2
    if fontfaces:
        hangul_ff = fontfaces[0]
        for f_el in hangul_ff:
            if _local(f_el.tag) == "font":
                font_name_to_id[f_el.get("face", "")] = f_el.get("id", "0")
                if template_font is None:
                    template_font = f_el
        next_fid = max(
            (int(f.get("id", "0")) for f in hangul_ff if _local(f.tag) == "font" and (f.get("id") or "").isdigit()),
            default=1,
        ) + 1

    def ensure_font(raw_font: str) -> str:
        nonlocal next_fid
        fname = clean_font_name(raw_font)
        if fname in font_name_to_id:
            return font_name_to_id[fname]
        if template_font is None:
            return "0"
        fid_str = str(next_fid)
        font_name_to_id[fname] = fid_str
        for ff in fontfaces:
            nf = copy.deepcopy(template_font)
            nf.set("id", fid_str)
            nf.set("face", fname)
            ff.append(nf)
        next_fid += 1
        return fid_str

    # 2) charPr 등록
    char_props = next((el for el in h_root.iter() if _local(el.tag) == "charProperties"), None)
    char_map: dict[str, str] = {}
    if char_props is not None:
        base_cp = next((c for c in char_props if _local(c.tag) == "charPr" and c.get("id") == "0"), None)
        next_cid = max(
            (int(c.get("id", "0")) for c in char_props if _local(c.tag) == "charPr" and (c.get("id") or "").isdigit()),
            default=9,
        ) + 1
        for cs in (doc.get("styles") or {}).get("char", []):
            cid_key = str(cs.get("id", ""))
            if not cid_key or base_cp is None:
                continue
            cid_str = str(next_cid)
            next_cid += 1
            char_map[cid_key] = cid_str

            nc = copy.deepcopy(base_cp)
            nc.set("id", cid_str)
            nc.set("height", str(max(100, int(round(float(cs.get("size", 10.0)) * 100)))))
            color = cs.get("color") or "#000000"
            if re.match(r"^#[0-9A-Fa-f]{6}$", color):
                nc.set("textColor", color.upper())
            fid = ensure_font(cs.get("font", "함초롬돋움"))
            fref = next((c for c in nc if _local(c.tag) == "fontRef"), None)
            if fref is not None:
                for lang_attr in ("hangul", "latin", "hanja", "japanese", "other", "symbol", "user"):
                    fref.set(lang_attr, fid)

            ul_el = next((c for c in nc if _local(c.tag) == "underline"), None)
            if cs.get("underline") and ul_el is not None:
                ul_el.set("type", "BOTTOM")
                if cs.get("underlineShape"):
                    ul_el.set("shape", str(cs["underlineShape"]).upper())
            st_el = next((c for c in nc if _local(c.tag) == "strikeout"), None)
            if cs.get("strike") and st_el is not None:
                st_el.set("shape", "SOLID")

            ul_idx = next((idx for idx, c in enumerate(nc) if _local(c.tag) == "underline"), len(nc))
            if cs.get("italic"):
                nc.insert(ul_idx, etree.Element(HH + "italic"))
            if cs.get("bold"):
                nc.insert(ul_idx, etree.Element(HH + "bold"))
            # 실험 기록.md (2026-11-22): 위·아래첨자 = 맨 끝 <hh:supscript/>·<hh:subscript/>
            if cs.get("superscript") or cs.get("supscript"):
                nc.append(etree.Element(HH + "supscript"))
            elif cs.get("subscript"):
                nc.append(etree.Element(HH + "subscript"))
            char_props.append(nc)

    # 3) paraPr 등록
    para_props = next((el for el in h_root.iter() if _local(el.tag) == "paraProperties"), None)
    para_map: dict[str, str] = {}
    align_lut = {
        "left": "LEFT",
        "center": "CENTER",
        "right": "RIGHT",
        "justify": "JUSTIFY",
        "distribute": "DISTRIBUTE",
        "distribute_space": "DISTRIBUTE_SPACE",
    }
    if para_props is not None:
        base_pp = next((p for p in para_props if _local(p.tag) == "paraPr" and p.get("id") == "0"), None)
        next_pid = max(
            (int(p.get("id", "0")) for p in para_props if _local(p.tag) == "paraPr" and (p.get("id") or "").isdigit()),
            default=20,
        ) + 1
        for ps in (doc.get("styles") or {}).get("para", []):
            pid_key = str(ps.get("id", ""))
            if not pid_key or base_pp is None:
                continue
            pid_str = str(next_pid)
            next_pid += 1
            para_map[pid_key] = pid_str

            np_el = copy.deepcopy(base_pp)
            np_el.set("id", pid_str)
            al = align_lut.get(str(ps.get("align", "justify")).lower(), "JUSTIFY")
            al_el = next((c for c in np_el if _local(c.tag) == "align"), None)
            if al_el is not None:
                al_el.set("horizontal", al)

            ls_val = _snap_line_spacing(ps.get("lineSpacing", 160))
            indent_left = mm_to_hu(ps.get("indentLeft", 0))
            indent_first = int(round(float(ps.get("indentFirst", 0)) * MM_TO_HWPUNIT))
            space_before = mm_to_hu(ps.get("spaceBefore", 0))
            space_after = mm_to_hu(ps.get("spaceAfter", 0))

            sw = next((c for c in np_el if _local(c.tag) == "switch"), None)
            if sw is not None:
                for branch in sw:
                    bname = _local(branch.tag)
                    # 실험 기록.md (2026-11-24): case = 실제 HWPUNIT, default = 2배
                    mult = 1 if bname == "case" else 2
                    margin_el = next((c for c in branch if _local(c.tag) == "margin"), None)
                    if margin_el is not None:
                        for m_child in margin_el:
                            mn = _local(m_child.tag)
                            if mn == "intent":
                                m_child.set("value", str(indent_first * mult))
                            elif mn == "left":
                                m_child.set("value", str(indent_left * mult))
                            elif mn == "prev":
                                m_child.set("value", str(space_before * mult))
                            elif mn == "next":
                                m_child.set("value", str(space_after * mult))
                    ls_el = next((c for c in branch if _local(c.tag) == "lineSpacing"), None)
                    if ls_el is not None:
                        ls_type = str(ps.get("lineSpacingType", "PERCENT")).upper()
                        if ls_type == "FIXED":
                            ls_el.set("type", "FIXED")
                            ls_el.set("value", str(int(round(float(ps.get("lineSpacing", 16.0)) * 100 * mult))))
                        else:
                            ls_el.set("type", "PERCENT")
                            ls_el.set("value", str(ls_val))

            para_props.append(np_el)

    # 4) 표/장식 표 셀용 커스텀 borderFill 자동 등록 (fillColor + borderStyle)
    bf_props = next((el for el in h_root.iter() if _local(el.tag) == "borderFills"), None)
    bf_map: dict[tuple[str, str], str] = {}
    if bf_props is not None:
        base_bf = next((b for b in bf_props if _local(b.tag) == "borderFill" and b.get("id") == "2"), None)
        next_bf_id = max(
            (int(b.get("id", "1")) for b in bf_props if _local(b.tag) == "borderFill" and (b.get("id") or "").isdigit()),
            default=2,
        ) + 1

        def _collect_cell_styles(blocks: list[dict[str, Any]]) -> None:
            nonlocal next_bf_id
            for blk in blocks:
                if blk.get("type") == "table":
                    t_border = str(blk.get("borderStyle", "solid")).lower()
                    for row in blk.get("rows") or []:
                        for cell in row.get("cells") or []:
                            fc = (cell.get("fillColor") or "").upper()
                            bs = str(cell.get("borderStyle") or t_border).lower()
                            if (fc and re.match(r"^#[0-9A-Fa-f]{6}$", fc)) or bs in ("none", "bottom_only", "solid"):
                                key = (fc, bs)
                                if key not in bf_map and base_bf is not None:
                                    bf_id = str(next_bf_id)
                                    next_bf_id += 1
                                    bf_map[key] = bf_id
                                    nb = copy.deepcopy(base_bf)
                                    nb.set("id", bf_id)
                                    for side in ("leftBorder", "rightBorder", "topBorder", "bottomBorder"):
                                        s_el = next((c for c in nb if _local(c.tag) == side), None)
                                        if s_el is None:
                                            continue
                                        if bs == "none":
                                            s_el.set("type", "NONE")
                                        elif bs == "bottom_only":
                                            s_el.set("type", "SOLID" if side == "bottomBorder" else "NONE")
                                            if side == "bottomBorder":
                                                s_el.set("width", "0.4 mm")
                                                s_el.set("color", fc or "#0070C0")
                                        else:
                                            s_el.set("type", "SOLID")
                                            s_el.set("width", "0.12 mm")
                                            s_el.set("color", "#000000")
                                    if fc and re.match(r"^#[0-9A-Fa-f]{6}$", fc):
                                        fb_el = next((c for c in nb if _local(c.tag) == "fillBrush"), None)
                                        if fb_el is None:
                                            fb_el = etree.SubElement(nb, HC + "fillBrush")
                                        wb = next((c for c in fb_el if _local(c.tag) == "winBrush"), None)
                                        if wb is None:
                                            wb = etree.SubElement(fb_el, HC + "winBrush", faceColor=fc, hatchColor="#000000", alpha="0")
                                        else:
                                            wb.set("faceColor", fc)
                                    bf_props.append(nb)
                            _collect_cell_styles(cell.get("blocks") or [])
                elif blk.get("type") == "textbox":
                    _collect_cell_styles(blk.get("blocks") or [])

        for sec in doc.get("sections") or []:
            _collect_cell_styles(sec.get("blocks") or [])

    _fix_header_counts(h_root)
    h_bytes = XML_DECL + b"\n" + etree.tostring(h_root, encoding="utf-8", xml_declaration=False)
    return h_bytes, char_map, para_map, bf_map


def _make_equation_el(
    script: str,
    id_gen: _IdGen,
    char_size_pt: float = 10.0,
    placement: str = "inline",
    bbox: dict | None = None,
) -> etree._Element:
    eid = id_gen.next_id()
    w, h = estimate_equation_size_hu(script, base_pt=char_size_pt, bbox_mm=bbox)
    treat_as_char = "0" if placement == "fixed" and bbox and bbox.get("x") is not None else "1"
    eq = etree.Element(
        HP + "equation",
        id=str(eid),
        zOrder="0",
        numberingType="EQUATION",
        textWrap="TOP_AND_BOTTOM",
        textFlow="BOTH_SIDES",
        lock="0",
        dropcapstyle="None",
        version="Equation Version 60",
        baseLine="66",
        textColor="#000000",
        baseUnit=str(max(500, int(round(char_size_pt * 100)))),
        lineMode="CHAR",
        font="HancomEQN",
    )
    etree.SubElement(eq, HP + "sz", width=str(w), widthRelTo="ABSOLUTE", height=str(h), heightRelTo="ABSOLUTE", protect="0")
    if treat_as_char == "0" and bbox:
        etree.SubElement(
            eq,
            HP + "pos",
            treatAsChar="0",
            affectLSpacing="0",
            flowWithText="0",
            allowOverlap="1",
            holdAnchorAndSO="0",
            vertRelTo="PAPER",
            horzRelTo="PAPER",
            vertAlign="TOP",
            horzAlign="LEFT",
            vertOffset=str(mm_to_hu(bbox.get("y"))),
            horzOffset=str(mm_to_hu(bbox.get("x"))),
        )
    else:
        etree.SubElement(
            eq,
            HP + "pos",
            treatAsChar="1",
            affectLSpacing="0",
            flowWithText="1",
            allowOverlap="0",
            holdAnchorAndSO="0",
            vertRelTo="PARA",
            horzRelTo="PARA",
            vertAlign="TOP",
            horzAlign="LEFT",
            vertOffset="0",
            horzOffset="0",
        )
    etree.SubElement(eq, HP + "outMargin", left="56", right="56", top="0", bottom="0")
    etree.SubElement(eq, HP + "shapeComment").text = "수식입니다."
    etree.SubElement(eq, HP + "script").text = latex_to_hwp_eqn(script)
    return eq


def _make_rect_or_textbox(
    blk: dict[str, Any],
    id_gen: _IdGen,
    char_map: dict[str, str],
    para_map: dict[str, str],
    char_size_map: dict[str, float],
    is_textbox: bool,
    figure_ids: dict[str, str] | None = None,
    bf_map: dict[tuple[str, str], str] | None = None,
) -> etree._Element:
    instid = id_gen.next_id()
    eid = instid + 1073741823
    bbox = blk.get("bbox") or {"x": 20, "y": 20, "w": 50, "h": 15}
    w = max(283, mm_to_hu(bbox.get("w"), 10000))
    h = max(283, mm_to_hu(bbox.get("h"), 5000))
    placement = blk.get("placement", "fixed")
    treat_as_char = "0" if placement == "fixed" else "1"

    rect = etree.Element(
        HP + "rect",
        id=str(eid),
        zOrder="1",
        numberingType="PICTURE",
        textWrap="IN_FRONT_OF_TEXT",
        textFlow="BOTH_SIDES",
        lock="0",
        dropcapstyle="None",
        href="",
        groupLevel="0",
        instid=str(instid),
        ratio="0",
    )
    etree.SubElement(rect, HP + "offset", x="0", y="0")
    etree.SubElement(rect, HP + "orgSz", width=str(w), height=str(h))
    etree.SubElement(rect, HP + "curSz", width="0", height="0")
    etree.SubElement(rect, HP + "flip", horizontal="0", vertical="0")
    etree.SubElement(rect, HP + "rotationInfo", angle="0", centerX=str(w // 2), centerY=str(h // 2), rotateimage="1")
    rinfo = etree.SubElement(rect, HP + "renderingInfo")
    etree.SubElement(rinfo, HC + "transMatrix", e1="1", e2="0", e3="0", e4="0", e5="1", e6="0")
    etree.SubElement(rinfo, HC + "scaMatrix", e1="1", e2="0", e3="0", e4="0", e5="1", e6="0")
    etree.SubElement(rinfo, HC + "rotMatrix", e1="1", e2="0", e3="0", e4="0", e5="1", e6="0")

    border = blk.get("border") or blk.get("line") or {}
    b_color = border.get("color", "#000000")
    b_width = str(max(0, int(round(float(border.get("width", 0.12)) * 275))))
    etree.SubElement(
        rect,
        HP + "lineShape",
        color=b_color,
        width=b_width if b_width != "0" else "33",
        style="NONE" if border.get("width") == 0 else "SOLID",
        endCap="FLAT",
        headStyle="NORMAL",
        tailStyle="NORMAL",
        headfill="1",
        tailfill="1",
        headSz="MEDIUM_MEDIUM",
        tailSz="MEDIUM_MEDIUM",
        outlineStyle="NORMAL",
        alpha="0",
    )
    fb = etree.SubElement(rect, HC + "fillBrush")
    etree.SubElement(fb, HC + "winBrush", faceColor="#FFFFFF", hatchColor="#000000", alpha="0")
    etree.SubElement(rect, HP + "shadow", type="NONE", color="#B2B2B2", offsetX="0", offsetY="0", alpha="0")

    if is_textbox:
        dt = etree.SubElement(rect, HP + "drawText", lastWidth=str(w), name="", editable="0")
        sl = etree.SubElement(
            dt,
            HP + "subList",
            id="",
            textDirection="HORIZONTAL",
            lineWrap="BREAK",
            vertAlign="CENTER",
            linkListIDRef="0",
            linkListNextIDRef="0",
            textWidth="0",
            textHeight="0",
            hasTextRef="0",
            hasNumRef="0",
        )
        inner_blocks = blk.get("blocks") or []
        if not inner_blocks:
            inner_blocks = [{"type": "paragraph", "paraStyle": "0", "runs": [{"text": "", "charStyle": "0"}]}]
        for ib in inner_blocks:
            sl.append(_build_block_p(ib, id_gen, char_map, para_map, char_size_map, figure_ids=figure_ids, bf_map=bf_map))
        pad = str(mm_to_hu(blk.get("padding", 1.0)))
        etree.SubElement(dt, HP + "textMargin", left=pad, right=pad, top=pad, bottom=pad)

    etree.SubElement(rect, HC + "pt0", x="0", y="0")
    etree.SubElement(rect, HC + "pt1", x=str(w), y="0")
    etree.SubElement(rect, HC + "pt2", x=str(w), y=str(h))
    etree.SubElement(rect, HC + "pt3", x="0", y=str(h))
    etree.SubElement(rect, HP + "sz", width=str(w), widthRelTo="ABSOLUTE", height=str(h), heightRelTo="ABSOLUTE", protect="0")
    if treat_as_char == "0":
        etree.SubElement(
            rect,
            HP + "pos",
            treatAsChar="0",
            affectLSpacing="0",
            flowWithText="0",
            allowOverlap="1",
            holdAnchorAndSO="0",
            vertRelTo="PAPER",
            horzRelTo="PAPER",
            vertAlign="TOP",
            horzAlign="LEFT",
            vertOffset=str(mm_to_hu(bbox.get("y"))),
            horzOffset=str(mm_to_hu(bbox.get("x"))),
        )
    else:
        etree.SubElement(
            rect,
            HP + "pos",
            treatAsChar="1",
            affectLSpacing="0",
            flowWithText="1",
            allowOverlap="0",
            holdAnchorAndSO="0",
            vertRelTo="PARA",
            horzRelTo="COLUMN",
            vertAlign="TOP",
            horzAlign="LEFT",
            vertOffset="0",
            horzOffset="0",
        )
    etree.SubElement(rect, HP + "outMargin", left="0", right="0", top="0", bottom="0")
    etree.SubElement(rect, HP + "shapeComment").text = "사각형입니다."
    return rect


def _make_line_el(blk: dict[str, Any], id_gen: _IdGen) -> etree._Element:
    instid = id_gen.next_id()
    eid = instid + 1073741823
    bbox = blk.get("bbox") or {"x": 20, "y": 20, "w": 50, "h": 0.3}
    w = max(100, mm_to_hu(bbox.get("w"), 10000))
    h = max(0, mm_to_hu(bbox.get("h"), 0))
    line_el = etree.Element(
        HP + "line",
        id=str(eid),
        zOrder="2",
        numberingType="PICTURE",
        textWrap="IN_FRONT_OF_TEXT",
        textFlow="BOTH_SIDES",
        lock="0",
        dropcapstyle="None",
        href="",
        groupLevel="0",
        instid=str(instid),
        isReverseHV="0",
    )
    etree.SubElement(line_el, HP + "offset", x="0", y="0")
    etree.SubElement(line_el, HP + "orgSz", width=str(w), height=str(max(80, h)))
    etree.SubElement(line_el, HP + "curSz", width="0", height="0")
    etree.SubElement(line_el, HP + "flip", horizontal="0", vertical="0")
    etree.SubElement(line_el, HP + "rotationInfo", angle="0", centerX=str(w // 2), centerY=str(max(80, h) // 2), rotateimage="1")
    rinfo = etree.SubElement(line_el, HP + "renderingInfo")
    etree.SubElement(rinfo, HC + "transMatrix", e1="1", e2="0", e3="0", e4="0", e5="1", e6="0")
    etree.SubElement(rinfo, HC + "scaMatrix", e1="1", e2="0", e3="0", e4="0", e5="1", e6="0")
    etree.SubElement(rinfo, HC + "rotMatrix", e1="1", e2="0", e3="0", e4="0", e5="1", e6="0")
    l_info = blk.get("line") or {}
    etree.SubElement(
        line_el,
        HP + "lineShape",
        color=l_info.get("color", "#000000"),
        width=str(max(33, int(round(float(l_info.get("width", 0.12)) * 275)))),
        style="SOLID",
        endCap="FLAT",
        headStyle="NORMAL",
        tailStyle="NORMAL",
        headfill="1",
        tailfill="1",
        headSz="MEDIUM_MEDIUM",
        tailSz="MEDIUM_MEDIUM",
        outlineStyle="NORMAL",
        alpha="0",
    )
    etree.SubElement(line_el, HP + "shadow", type="NONE", color="#B2B2B2", offsetX="0", offsetY="0", alpha="0")
    etree.SubElement(line_el, HC + "startPt", x="0", y="0")
    etree.SubElement(line_el, HC + "endPt", x=str(w), y=str(h))
    etree.SubElement(line_el, HP + "sz", width=str(w), widthRelTo="ABSOLUTE", height=str(max(80, h)), heightRelTo="ABSOLUTE", protect="0")
    etree.SubElement(
        line_el,
        HP + "pos",
        treatAsChar="0",
        affectLSpacing="0",
        flowWithText="0",
        allowOverlap="1",
        holdAnchorAndSO="0",
        vertRelTo="PAPER",
        horzRelTo="PAPER",
        vertAlign="TOP",
        horzAlign="LEFT",
        vertOffset=str(mm_to_hu(bbox.get("y"))),
        horzOffset=str(mm_to_hu(bbox.get("x"))),
    )
    etree.SubElement(line_el, HP + "outMargin", left="0", right="0", top="0", bottom="0")
    etree.SubElement(line_el, HP + "shapeComment").text = "선입니다."
    return line_el


def _make_table_el(
    blk: dict[str, Any],
    id_gen: _IdGen,
    char_map: dict[str, str],
    para_map: dict[str, str],
    char_size_map: dict[str, float],
    figure_ids: dict[str, str] | None = None,
    bf_map: dict[tuple[str, str], str] | None = None,
) -> etree._Element:
    eid = id_gen.next_id()
    col_widths_mm = blk.get("colWidths") or [40.0]
    col_widths_hu = [max(500, mm_to_hu(w, 5000)) for w in col_widths_mm]
    rows_data = blk.get("rows") or []
    row_cnt = max(1, len(rows_data))
    col_cnt = max(1, len(col_widths_hu))
    tbl_w = sum(col_widths_hu)
    bbox = blk.get("bbox")
    tbl_h = mm_to_hu((bbox or {}).get("h"), row_cnt * 2000) or (row_cnt * 2000)
    placement = blk.get("placement", "flow")
    treat_as_char = "0" if placement == "fixed" and bbox else "1"
    t_border = str(blk.get("borderStyle", "solid")).lower()
    tbl_bf_ref = (bf_map or {}).get(("", t_border), "2")

    tbl = etree.Element(
        HP + "tbl",
        id=str(eid),
        zOrder="0",
        numberingType="TABLE",
        textWrap="TOP_AND_BOTTOM",
        textFlow="BOTH_SIDES",
        lock="0",
        dropcapstyle="None",
        pageBreak="CELL",
        repeatHeader="1",
        rowCnt=str(row_cnt),
        colCnt=str(col_cnt),
        cellSpacing="0",
        borderFillIDRef=tbl_bf_ref,
        noAdjust="0",
    )
    etree.SubElement(tbl, HP + "sz", width=str(tbl_w), widthRelTo="ABSOLUTE", height=str(tbl_h), heightRelTo="ABSOLUTE", protect="0")
    if treat_as_char == "0" and bbox:
        # PyMuPDF 실측 bbox(x, y)는 용지 왼쪽 위(PAPER) 기준이므로 PAPER 유지
        etree.SubElement(
            tbl,
            HP + "pos",
            treatAsChar="0",
            affectLSpacing="0",
            flowWithText="0",
            allowOverlap="1",
            holdAnchorAndSO="0",
            vertRelTo="PAPER",
            horzRelTo="PAPER",
            vertAlign="TOP",
            horzAlign="LEFT",
            vertOffset=str(mm_to_hu(bbox.get("y"))),
            horzOffset=str(mm_to_hu(bbox.get("x"))),
        )
    else:
        # 실험 기록.md (tbl_basic / xml_inventory_dev): 기본 표 배치는 자리 차지(treatAsChar=0, PARA/COLUMN)
        etree.SubElement(
            tbl,
            HP + "pos",
            treatAsChar="0",
            affectLSpacing="0",
            flowWithText="1",
            allowOverlap="0",
            holdAnchorAndSO="0",
            vertRelTo="PARA",
            horzRelTo="COLUMN",
            vertAlign="TOP",
            horzAlign="LEFT",
            vertOffset="0",
            horzOffset="0",
        )
    etree.SubElement(tbl, HP + "outMargin", left="141", right="141", top="141", bottom="141")
    etree.SubElement(tbl, HP + "inMargin", left="510", right="510", top="141", bottom="141")

    occupied: set[tuple[int, int]] = set()
    default_rh = max(1000, tbl_h // row_cnt)

    for r_idx, row in enumerate(rows_data):
        tr = etree.SubElement(tbl, HP + "tr")
        row_h = mm_to_hu(row.get("height"), default_rh) or default_rh
        c_cursor = 0
        for cell in row.get("cells") or []:
            while (r_idx, c_cursor) in occupied and c_cursor < col_cnt:
                c_cursor += 1
            if c_cursor >= col_cnt:
                break
            r_span = max(1, int(cell.get("rowSpan", 1)))
            c_span = max(1, min(col_cnt - c_cursor, int(cell.get("colSpan", 1))))
            for dr in range(r_span):
                for dc in range(c_span):
                    occupied.add((r_idx + dr, c_cursor + dc))

            cell_w = sum(col_widths_hu[c_cursor : c_cursor + c_span])
            cell_h = row_h * r_span

            fc = (cell.get("fillColor") or "").upper()
            bs = str(cell.get("borderStyle") or t_border).lower()
            cell_bf_ref = (bf_map or {}).get((fc, bs), tbl_bf_ref)

            tc = etree.SubElement(
                tr,
                HP + "tc",
                name="",
                header="1" if r_idx == 0 else "0",
                hasMargin="0",
                protect="0",
                editable="0",
                dirty="0",
                borderFillIDRef=cell_bf_ref,
            )
            sl = etree.SubElement(
                tc,
                HP + "subList",
                id="",
                textDirection="HORIZONTAL",
                lineWrap="BREAK",
                vertAlign="CENTER",
                linkListIDRef="0",
                linkListNextIDRef="0",
                textWidth="0",
                textHeight="0",
                hasTextRef="0",
                hasNumRef="0",
            )
            c_blocks = cell.get("blocks") or []
            if not c_blocks:
                c_blocks = [{"type": "paragraph", "paraStyle": "0", "runs": [{"text": "", "charStyle": "0"}]}]
            for cb in c_blocks:
                sl.append(_build_block_p(cb, id_gen, char_map, para_map, char_size_map, figure_ids=figure_ids, bf_map=bf_map))

            etree.SubElement(tc, HP + "cellAddr", colAddr=str(c_cursor), rowAddr=str(r_idx))
            etree.SubElement(tc, HP + "cellSpan", colSpan=str(c_span), rowSpan=str(r_span))
            etree.SubElement(tc, HP + "cellSz", width=str(cell_w), height=str(cell_h))
            etree.SubElement(tc, HP + "cellMargin", left="510", right="510", top="141", bottom="141")
            c_cursor += c_span

    return tbl


def _make_pic_el(blk: dict[str, Any], id_gen: _IdGen, figure_ids: dict[str, str]) -> etree._Element:
    """크롭된 PNG 이미지를 <hp:pic> 개체로 생성."""
    instid = id_gen.next_id()
    eid = instid + 1073741823
    bbox = blk.get("bbox") or {"x": 20, "y": 20, "w": 60, "h": 45}
    w = max(500, mm_to_hu(bbox.get("w"), 15000))
    h = max(500, mm_to_hu(bbox.get("h"), 10000))
    placement = blk.get("placement", "flow")
    treat_as_char = "0" if placement == "fixed" else "1"
    src_name = Path(str(blk.get("src", ""))).name
    bin_item_id = figure_ids.get(src_name, Path(src_name).stem or "img0")

    pic = etree.Element(
        HP + "pic",
        id=str(eid),
        zOrder="0",
        numberingType="PICTURE",
        textWrap="TOP_AND_BOTTOM",
        textFlow="BOTH_SIDES",
        lock="0",
        dropcapstyle="None",
        href="",
        groupLevel="0",
        instid=str(instid),
        reverse="0",
    )
    etree.SubElement(pic, HP + "offset", x="0", y="0")
    etree.SubElement(pic, HP + "orgSz", width=str(w), height=str(h))
    etree.SubElement(pic, HP + "curSz", width="0", height="0")
    etree.SubElement(pic, HP + "flip", horizontal="0", vertical="0")
    etree.SubElement(pic, HP + "rotationInfo", angle="0", centerX=str(w // 2), centerY=str(h // 2), rotateimage="1")
    rinfo = etree.SubElement(pic, HP + "renderingInfo")
    etree.SubElement(rinfo, HC + "transMatrix", e1="1", e2="0", e3="0", e4="0", e5="1", e6="0")
    etree.SubElement(rinfo, HC + "scaMatrix", e1="1", e2="0", e3="0", e4="0", e5="1", e6="0")
    etree.SubElement(rinfo, HC + "rotMatrix", e1="1", e2="0", e3="0", e4="0", e5="1", e6="0")
    img_rect = etree.SubElement(pic, HP + "imgRect")
    etree.SubElement(img_rect, HC + "pt0", x="0", y="0")
    etree.SubElement(img_rect, HC + "pt1", x=str(w), y="0")
    etree.SubElement(img_rect, HC + "pt2", x=str(w), y=str(h))
    etree.SubElement(img_rect, HC + "pt3", x="0", y=str(h))
    etree.SubElement(pic, HP + "imgClip", left="0", right=str(w), top="0", bottom=str(h))
    etree.SubElement(pic, HP + "inMargin", left="0", right="0", top="0", bottom="0")
    etree.SubElement(pic, HP + "imgDim", dimwidth=str(w), dimheight=str(h))
    etree.SubElement(pic, HC + "img", binaryItemIDRef=bin_item_id, bright="0", contrast="0", effect="REAL_PIC", alpha="0")
    etree.SubElement(pic, HP + "effects")
    etree.SubElement(pic, HP + "sz", width=str(w), widthRelTo="ABSOLUTE", height=str(h), heightRelTo="ABSOLUTE", protect="0")
    if treat_as_char == "0":
        etree.SubElement(
            pic,
            HP + "pos",
            treatAsChar="0",
            affectLSpacing="0",
            flowWithText="0",
            allowOverlap="1",
            holdAnchorAndSO="0",
            vertRelTo="PAPER",
            horzRelTo="PAPER",
            vertAlign="TOP",
            horzAlign="LEFT",
            vertOffset=str(mm_to_hu(bbox.get("y"))),
            horzOffset=str(mm_to_hu(bbox.get("x"))),
        )
    else:
        etree.SubElement(
            pic,
            HP + "pos",
            treatAsChar="1",
            affectLSpacing="0",
            flowWithText="1",
            allowOverlap="0",
            holdAnchorAndSO="0",
            vertRelTo="PARA",
            horzRelTo="COLUMN",
            vertAlign="TOP",
            horzAlign="LEFT",
            vertOffset="0",
            horzOffset="0",
        )
    etree.SubElement(pic, HP + "outMargin", left="0", right="0", top="0", bottom="0")
    etree.SubElement(pic, HP + "shapeComment").text = "그림입니다."
    return pic


def _build_block_p(
    blk: dict[str, Any],
    id_gen: _IdGen,
    char_map: dict[str, str],
    para_map: dict[str, str],
    char_size_map: dict[str, float],
    figure_ids: dict[str, str] | None = None,
    bf_map: dict[tuple[str, str], str] | None = None,
) -> etree._Element:
    """하나의 JSON 블록을 <hp:p> 요소로 변환."""
    btype = blk.get("type", "paragraph")
    p_ref = para_map.get(str(blk.get("paraStyle", "0")), "0")
    p_break = "1" if blk.get("pageBreakBefore") else "0"
    c_break = "1" if blk.get("columnBreakBefore") else "0"
    p_el = etree.Element(
        HP + "p",
        id="0",
        paraPrIDRef=p_ref,
        styleIDRef="0",
        pageBreak=p_break,
        columnBreak=c_break,
        merged="0",
    )

    if btype == "paragraph":
        runs = blk.get("runs") or []
        if not runs:
            run_el = etree.SubElement(p_el, HP + "run", charPrIDRef="0")
            etree.SubElement(run_el, HP + "t")
        else:
            for r in runs:
                c_key = str(r.get("charStyle", "0"))
                c_ref = char_map.get(c_key, "0")
                run_el = etree.SubElement(p_el, HP + "run", charPrIDRef=c_ref)
                if "equation" in r:
                    eq_el = _make_equation_el(
                        r["equation"],
                        id_gen,
                        char_size_pt=char_size_map.get(c_key, 10.0),
                        placement="inline",
                        bbox=r.get("bbox"),
                    )
                    run_el.append(eq_el)
                elif "control" in r:
                    t_el = etree.SubElement(run_el, HP + "t")
                    ctrl = r["control"]
                    if ctrl == "lineBreak":
                        etree.SubElement(t_el, HP + "lineBreak")
                    elif ctrl == "tab":
                        etree.SubElement(t_el, HP + "tab")
                else:
                    t_el = etree.SubElement(run_el, HP + "t")
                    t_el.text = r.get("text", "")
    elif btype == "equation":
        c_key = str(blk.get("charStyle", "0"))
        c_ref = char_map.get(c_key, "0")
        run_el = etree.SubElement(p_el, HP + "run", charPrIDRef=c_ref)
        run_el.append(
            _make_equation_el(
                blk.get("latex", ""),
                id_gen,
                char_size_pt=char_size_map.get(c_key, 10.0),
                placement=blk.get("placement", "flow"),
                bbox=blk.get("bbox"),
            )
        )
        etree.SubElement(run_el, HP + "t")
    elif btype == "textbox":
        run_el = etree.SubElement(p_el, HP + "run", charPrIDRef="0")
        run_el.append(
            _make_rect_or_textbox(
                blk, id_gen, char_map, para_map, char_size_map, is_textbox=True, figure_ids=figure_ids, bf_map=bf_map
            )
        )
        etree.SubElement(run_el, HP + "t")
    elif btype == "table":
        run_el = etree.SubElement(p_el, HP + "run", charPrIDRef="0")
        run_el.append(
            _make_table_el(blk, id_gen, char_map, para_map, char_size_map, figure_ids=figure_ids, bf_map=bf_map)
        )
        etree.SubElement(run_el, HP + "t")
    elif btype == "shape":
        run_el = etree.SubElement(p_el, HP + "run", charPrIDRef="0")
        st = blk.get("shapeType", "rect")
        if st == "line":
            run_el.append(_make_line_el(blk, id_gen))
        else:
            run_el.append(
                _make_rect_or_textbox(
                    blk, id_gen, char_map, para_map, char_size_map, is_textbox=False, figure_ids=figure_ids, bf_map=bf_map
                )
            )
        etree.SubElement(run_el, HP + "t")
    elif btype == "image" and figure_ids:
        src_name = Path(str(blk.get("src", ""))).name
        if src_name in figure_ids:
            run_el = etree.SubElement(p_el, HP + "run", charPrIDRef="0")
            run_el.append(_make_pic_el(blk, id_gen, figure_ids))
            etree.SubElement(run_el, HP + "t")
        else:
            run_el = etree.SubElement(p_el, HP + "run", charPrIDRef="0")
            etree.SubElement(run_el, HP + "t")
    else:
        run_el = etree.SubElement(p_el, HP + "run", charPrIDRef="0")
        etree.SubElement(run_el, HP + "t")

    return p_el


def _build_section_from_json(
    doc: dict[str, Any],
    char_map: dict[str, str],
    para_map: dict[str, str],
    page_size_hwpunit: tuple[int, int] | None = None,
    figure_ids: dict[str, str] | None = None,
    bf_map: dict[tuple[str, str], str] | None = None,
) -> bytes:
    _, base_sec_str = load_base_xml_parts()
    base_sec = etree.fromstring(base_sec_str.encode("utf-8"))
    base_secpr = copy.deepcopy(next(el for el in base_sec.iter() if _local(el.tag) == "secPr"))
    base_colpr = copy.deepcopy(next(el for el in base_sec.iter() if _local(el.tag) == "colPr"))

    # 용지·여백 설정
    pg = doc.get("page") or {}
    if page_size_hwpunit is not None:
        w_hu, h_hu = page_size_hwpunit
    else:
        w_hu = mm_to_hu(pg.get("width", 210.0), 59528)
        h_hu = mm_to_hu(pg.get("height", 297.0), 84186)

    pagepr = next(el for el in base_secpr.iter() if _local(el.tag) == "pagePr")
    is_landscape = w_hu > h_hu
    pagepr.set("landscape", "NARROWLY" if is_landscape else "WIDELY")
    pagepr.set("width", str(min(w_hu, h_hu)))
    pagepr.set("height", str(max(w_hu, h_hu)))

    mg = pg.get("margin") or {}
    margin_el = next(el for el in pagepr.iter() if _local(el.tag) == "margin")
    for k, default_mm in (("left", 20.0), ("right", 20.0), ("top", 20.0), ("bottom", 15.0), ("header", 10.0), ("footer", 10.0)):
        margin_el.set(k, str(mm_to_hu(mg.get(k, default_mm))))

    sections = doc.get("sections") or [{"columns": {"count": 1}, "blocks": []}]
    sec0 = sections[0]
    cols = sec0.get("columns") or {}
    col_cnt = max(1, int(cols.get("count", 1)))
    col_gap = mm_to_hu(cols.get("gap", 4.0)) if col_cnt > 1 else 0
    base_colpr.set("colCount", str(col_cnt))
    base_colpr.set("sameGap", str(col_gap))
    if col_cnt > 1 and cols.get("colLine"):
        cl = cols["colLine"] if isinstance(cols["colLine"], dict) else {}
        etree.SubElement(
            base_colpr,
            HP + "colLine",
            type=str(cl.get("type", "SOLID")),
            width=str(cl.get("width", "0.12 mm")),
            color=str(cl.get("color", "#000000")),
        )

    # 루트 <hs:sec> 생성
    s_root = etree.Element(base_sec.tag, nsmap=base_sec.nsmap)
    id_gen = _IdGen()
    char_size_map = {
        str(cs.get("id", "")): float(cs.get("size", 10.0))
        for cs in (doc.get("styles") or {}).get("char", [])
    }

    # 첫 문단 (secPr + colPr 전용, 본문 블록들은 이어지는 문단으로)
    first_p = etree.SubElement(
        s_root,
        HP + "p",
        id="3121190098",
        paraPrIDRef="0",
        styleIDRef="0",
        pageBreak="0",
        columnBreak="0",
        merged="0",
    )
    first_run = etree.SubElement(first_p, HP + "run", charPrIDRef="0")
    first_run.append(base_secpr)
    ctrl_el = etree.SubElement(first_run, HP + "ctrl")
    ctrl_el.append(base_colpr)

    # 실험 기록.md (2026-11-23): 첫 문단 둘째 run에 pageNum·header·footer 컨트롤
    hf_items: list[tuple[str, Any]] = []
    if doc.get("header"):
        hf_items.append(("header", doc["header"]))
    if doc.get("footer"):
        hf_items.append(("footer", doc["footer"]))
    if doc.get("pageNumber"):
        hf_items.append(("pageNumber", doc["pageNumber"]))
    if hf_items:
        hf_run = etree.SubElement(first_p, HP + "run", charPrIDRef="0")
        for kind, val in hf_items:
            c_el = etree.SubElement(hf_run, HP + "ctrl")
            if kind in ("header", "footer"):
                cfg = val if isinstance(val, dict) else {"blocks": [{"type": "paragraph", "paraStyle": "0", "runs": [{"text": str(val), "charStyle": "0"}]}]}
                hf_el = etree.SubElement(
                    c_el,
                    HP + kind,
                    id=str(id_gen.next_id()),
                    applyPageType=str(cfg.get("applyPageType", "BOTH")).upper(),
                )
                sl = etree.SubElement(
                    hf_el,
                    HP + "subList",
                    id="",
                    textDirection="HORIZONTAL",
                    lineWrap="BREAK",
                    vertAlign="TOP",
                    linkListIDRef="0",
                    linkListNextIDRef="0",
                    textWidth=str(max(10000, w_hu - 11338)),
                    textHeight="4252",
                    hasTextRef="0",
                    hasNumRef="0",
                )
                inner_blocks = cfg.get("blocks") or []
                if not inner_blocks and cfg.get("text") is not None:
                    inner_blocks = [{"type": "paragraph", "paraStyle": str(cfg.get("paraStyle", "0")), "runs": [{"text": str(cfg["text"]), "charStyle": str(cfg.get("charStyle", "0"))}]}]
                if not inner_blocks:
                    inner_blocks = [{"type": "paragraph", "paraStyle": "0", "runs": [{"text": "", "charStyle": "0"}]}]
                for ib in inner_blocks:
                    sl.append(_build_block_p(ib, id_gen, char_map, para_map, char_size_map, figure_ids=figure_ids, bf_map=bf_map))
            elif kind == "pageNumber":
                pn = val if isinstance(val, dict) else {}
                etree.SubElement(
                    c_el,
                    HP + "pageNum",
                    pos=str(pn.get("pos", "BOTTOM_CENTER")).upper(),
                    formatType=str(pn.get("formatType", "DIGIT")).upper(),
                    sideChar=str(pn.get("sideChar", "-")),
                )

    all_blocks = [b for s in sections for b in (s.get("blocks") or [])]

    # 다중 페이지 문서에서 bbox.page가 바뀌는 지점에 자동으로 pageBreak="1" 보장 (1·2쪽 겹침 방지)
    cur_page = 1
    for blk in all_blocks:
        if blk.get("pageBreakBefore"):
            cur_page += 1
            continue
        blk_page = (blk.get("bbox") or {}).get("page")
        if blk_page is not None and int(blk_page) > cur_page:
            blk["pageBreakBefore"] = True
            cur_page = int(blk_page)

    if all_blocks:
        first_blk = all_blocks[0]
        built_first = _build_block_p(
            first_blk, id_gen, char_map, para_map, char_size_map, figure_ids=figure_ids, bf_map=bf_map
        )
        first_p.set("paraPrIDRef", built_first.get("paraPrIDRef", "0"))
        for child in built_first:
            first_p.append(child)
        for blk in all_blocks[1:]:
            s_root.append(
                _build_block_p(blk, id_gen, char_map, para_map, char_size_map, figure_ids=figure_ids, bf_map=bf_map)
            )
    else:
        r_empty = etree.SubElement(first_p, HP + "run", charPrIDRef="0")
        etree.SubElement(r_empty, HP + "t")

    return XML_DECL + b"\n" + etree.tostring(s_root, encoding="utf-8", xml_declaration=False)


def merge_layout_shell(doc: dict[str, Any], shell: dict[str, Any] | None) -> dict[str, Any]:
    """전처리가 추출한 실측 레이아웃 껍데기(page, styles, table_shells)를 LLM 출력 JSON과 자동 병합."""
    if not shell:
        return doc
    merged = copy.deepcopy(doc)

    # 1) page / margin: LLM이 생략했으면 실측 껍데기 그대로 사용
    if "page" not in merged or not merged["page"]:
        merged["page"] = copy.deepcopy(shell["page"])
    else:
        merged["page"].setdefault("width", shell["page"]["width"])
        merged["page"].setdefault("height", shell["page"]["height"])
        if not merged["page"].get("margin"):
            merged["page"]["margin"] = copy.deepcopy(shell["page"]["margin"])

    # 2) styles: 실측 스타일을 기본으로 깔고, LLM이 새로 만든 ID만 뒤에 추가
    sh_styles = shell.get("styles") or {}
    m_styles = merged.setdefault("styles", {})
    for kind in ("char", "para"):
        base_list = copy.deepcopy(sh_styles.get(kind, []))
        base_ids = {str(x.get("id")) for x in base_list}
        for item in m_styles.get(kind) or []:
            if str(item.get("id")) not in base_ids:
                base_list.append(item)
                base_ids.add(str(item.get("id")))
        m_styles[kind] = base_list

    # 3) table_id ("T0", "T1" ...)가 지정된 표 블록에 실측 bbox, colWidths, rowHeights 자동 주입
    t_shells = shell.get("table_shells") or {}

    def _apply_shell_to_blocks(blocks: list[dict[str, Any]]) -> None:
        for blk in blocks:
            if blk.get("type") == "table":
                tid = blk.get("table_id")
                if tid and tid in t_shells:
                    ts = t_shells[tid]
                    blk.setdefault("placement", "fixed")
                    if not blk.get("bbox"):
                        blk["bbox"] = copy.deepcopy(ts["bbox"])
                    if (not blk.get("colWidths")) and ts.get("colWidths"):
                        blk["colWidths"] = list(ts["colWidths"])
                    rh_list = ts.get("rowHeights") or []
                    for r_i, row in enumerate(blk.get("rows") or []):
                        if row.get("height") is None and r_i < len(rh_list):
                            row["height"] = rh_list[r_i]
                        for cell in row.get("cells") or []:
                            _apply_shell_to_blocks(cell.get("blocks") or [])
            elif blk.get("type") == "textbox":
                _apply_shell_to_blocks(blk.get("blocks") or [])

    for sec in merged.get("sections") or []:
        _apply_shell_to_blocks(sec.get("blocks") or [])

    return merged


def apply_json_patch(doc: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """[Phase 4] JSON 전체 재작성 대신 레이아웃 파라미터만 안전하게 수정하는 패치 적용기.

    지원 패치 키:
      - margin_delta: {"top": +2.0, "bottom": -1.0, "left": 0.0, "right": 0.0} (mm 가감)
      - margin_set: {"top": 18.0, ...} (mm 직접 설정)
      - columns_update: {"count": 2, "gap": 8.0}
      - para_updates: {"p0": {"lineSpacing": 150, "spaceBefore": 1.5, "spaceAfter": 2.0}}
      - table_row_height_scale: {"0": 1.15} (sections[0].blocks 중 k번째 table의 모든 row.height 배율 조정)
      - block_updates: [{"index": 12, "columnBreakBefore": true, "pageBreakBefore": false, "placement": "flow"}]
      - fixed_bbox_updates: [{"index": 5, "x": 20.0, "y": 45.0, "w": 170.0, "h": 40.0}]
    """
    out = copy.deepcopy(doc)

    # 1) 여백 보정
    mg = out.setdefault("page", {}).setdefault("margin", {})
    for k, dv in (patch.get("margin_delta") or {}).items():
        if k in ("top", "bottom", "left", "right", "header", "footer"):
            cur = float(mg.get(k, 15.0))
            mg[k] = round(max(2.0, min(60.0, cur + float(dv))), 2)
    for k, v in (patch.get("margin_set") or {}).items():
        if k in ("top", "bottom", "left", "right", "header", "footer"):
            mg[k] = round(max(2.0, min(60.0, float(v))), 2)

    # 2) 단 설정 보정
    secs = out.get("sections") or []
    if secs and isinstance(patch.get("columns_update"), dict):
        cols = secs[0].setdefault("columns", {})
        for k in ("count", "gap"):
            if k in patch["columns_update"]:
                cols[k] = patch["columns_update"][k]

    # 3) 문단 스타일(lineSpacing, spaceBefore, spaceAfter 등) 보정
    para_list = out.setdefault("styles", {}).setdefault("para", [])
    para_by_id = {str(p.get("id")): p for p in para_list}
    for pid, upd in (patch.get("para_updates") or {}).items():
        if str(pid) in para_by_id and isinstance(upd, dict):
            for k in ("align", "lineSpacing", "indentLeft", "indentFirst", "spaceBefore", "spaceAfter"):
                if k in upd:
                    para_by_id[str(pid)][k] = upd[k]

    # 4) 표 행 높이 일괄 스케일링
    blocks = secs[0].get("blocks", []) if secs else []
    tbl_indices = [i for i, b in enumerate(blocks) if b.get("type") == "table"]
    for t_key, scale in (patch.get("table_row_height_scale") or {}).items():
        try:
            t_ord = int(t_key)
            sc = max(0.5, min(2.0, float(scale)))
            if 0 <= t_ord < len(tbl_indices):
                tbl = blocks[tbl_indices[t_ord]]
                if tbl.get("bbox") and tbl["bbox"].get("h"):
                    tbl["bbox"]["h"] = round(float(tbl["bbox"]["h"]) * sc, 2)
                for row in tbl.get("rows") or []:
                    if row.get("height") is not None:
                        row["height"] = round(max(2.5, float(row["height"]) * sc), 2)
        except Exception:
            continue

    # 5) 특정 블록 플래그/배치 보정
    for bu in patch.get("block_updates") or []:
        if not isinstance(bu, dict) or "index" not in bu:
            continue
        idx = int(bu["index"])
        if 0 <= idx < len(blocks):
            for k in ("columnBreakBefore", "pageBreakBefore", "placement", "paraStyle"):
                if k in bu:
                    blocks[idx][k] = bu[k]

    # 6) 특정 fixed 블록 bbox 보정
    for fu in patch.get("fixed_bbox_updates") or []:
        if not isinstance(fu, dict) or "index" not in fu:
            continue
        idx = int(fu["index"])
        if 0 <= idx < len(blocks):
            bb = blocks[idx].setdefault("bbox", {"page": 1, "x": 20.0, "y": 20.0, "w": 50.0, "h": 20.0})
            for k in ("page", "x", "y", "w", "h"):
                if k in fu:
                    bb[k] = fu[k]

    return out


def build_hwpx_from_json_dict(
    doc: dict[str, Any],
    out_hwpx: Path,
    page_size_hwpunit: tuple[int, int] | None = None,
    layout_shell: dict[str, Any] | None = None,
    figures: list[dict[str, Any]] | None = None,
    pdf_equations: list[dict[str, Any]] | None = None,
) -> tuple[Path, dict[str, Any]]:
    """이미 파싱된 JSON dict → 껍데기/실측 수식 크기 병합 → HWPX 패키징."""
    doc = merge_layout_shell(doc, layout_shell)
    doc = attach_measured_equation_sizes(doc, pdf_equations)
    figure_ids = {Path(fg["filename"]).name: Path(fg["filename"]).stem for fg in (figures or [])}
    h_bytes, char_map, para_map, bf_map = _build_header_from_json(doc)
    s_bytes = _build_section_from_json(
        doc,
        char_map,
        para_map,
        page_size_hwpunit=page_size_hwpunit,
        figure_ids=figure_ids,
        bf_map=bf_map,
    )

    out_hwpx = Path(out_hwpx).resolve()
    out_hwpx.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="hwpx_json_") as tmp:
        work = Path(tmp)
        with zipfile.ZipFile(BASE_TEMPLATE_HWPX, "r") as z:
            z.extractall(work)
        (work / "Contents" / "header.xml").write_bytes(h_bytes)
        (work / "Contents" / "section0.xml").write_bytes(s_bytes)
        if figures:
            _register_figures_in_manifest(work, figures)
        pack_hwpx_dir(work, out_hwpx)

    return out_hwpx, doc


def build_hwpx_from_json(
    llm_text: str,
    out_hwpx: Path,
    page_size_hwpunit: tuple[int, int] | None = None,
    layout_shell: dict[str, Any] | None = None,
    figures: list[dict[str, Any]] | None = None,
    pdf_equations: list[dict[str, Any]] | None = None,
) -> tuple[Path, dict[str, Any]]:
    """LLM이 생성한 중간 JSON 문자열 → 실측 레이아웃·수식 병합 → HWPX 패키징."""
    doc = extract_json_block(llm_text)
    return build_hwpx_from_json_dict(
        doc,
        out_hwpx,
        page_size_hwpunit=page_size_hwpunit,
        layout_shell=layout_shell,
        figures=figures,
        pdf_equations=pdf_equations,
    )
