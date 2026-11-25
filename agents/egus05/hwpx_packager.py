"""HWPX XML 추출 · 검증 · 보정 · 패키징 유틸리티 (A안: 직접 XML 생성용)

역할:
  1. LLM 응답에서 <header_xml>...</header_xml>, <section0_xml>...</section0_xml> 추출
  2. lxml로 XML 문법 검증 (실패 시 Self-Refine용 구체적 오류 메시지 반환)
  3. M0 통과율을 높이기 위한 안전 보정:
     - header.xml 내 itemCnt / fontCnt 자동 동기화
     - section0.xml 내 linesegarray 자식 비우기 (한글 자동 줄바꿈 재계산 유도)
  4. eval/tests/test_metrics.hwpx 의 정상 보일러플레이트(mimetype, META-INF/*, content.hpf 등)를
     기반으로 삼고, 공용 tools/pack_hwpx.py 의 pack()으로 최종 .hwpx 생성
"""
from __future__ import annotations

import copy
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from lxml import etree

HH_NS = "{http://www.hancom.co.kr/hwpml/2011/head}"

FONT_NAME_MAP = {
    "malgungothic": "맑은 고딕",
    "malgun gothic": "맑은 고딕",
    "batang": "바탕",
    "batangche": "바탕체",
    "gulim": "굴림",
    "gulimche": "굴림체",
    "dotum": "돋움",
    "dotumche": "돋움체",
    "gungsuh": "궁서",
    "hcrbatang": "함초롬바탕",
    "hcrdotum": "함초롬돋움",
    "nanumgothic": "나눔고딕",
    "nanummyeongjo": "나눔명조",
    "nanumbarunpen": "나눔바른펜",
    "nanumbarungothic": "나눔바른고딕",
    "hyheadlinem": "HY헤드라인M",
    "hyheadline": "HY헤드라인M",
    "hyhaeseo": "HY해서",
    "hygothic": "HY중고딕",
    "hygraphic": "HY그래픽",
    "kopubworldbatang": "KoPubWorld바탕체",
    "kopubworlddotum": "KoPubWorld돋움체",
    "hancomgothic": "한컴 고딕",
    "hancombaekje": "한컴 백제",
    "humanmyungjo": "휴먼명조",
    "humangothic": "휴먼고딕",
}

PARA_PRESETS: list[tuple[str, int, str]] = [
    ("LEFT", 125, "왼쪽 정렬, 좁은 줄간격 125% (표 셀·밀집 본문)"),
    ("CENTER", 125, "가운데 정렬, 좁은 줄간격 125% (제목·표 헤더·쪽번호)"),
    ("RIGHT", 125, "오른쪽 정렬, 좁은 줄간격 125% (수치·부서명·날짜)"),
    ("JUSTIFY", 130, "양쪽 정렬, 좁은 줄간격 130% (밀집 본문)"),
    ("LEFT", 145, "왼쪽 정렬, 보통 줄간격 145%"),
    ("CENTER", 145, "가운데 정렬, 보통 줄간격 145%"),
    ("JUSTIFY", 150, "양쪽 정렬, 보통 줄간격 150%"),
    ("JUSTIFY", 160, "양쪽 정렬, 표준 줄간격 160%"),
]


def clean_font_name(pdf_font: str) -> str:
    """PDF 서브셋 접두어(ABCDEF+)와 스타일 접미어(-Bold 등)를 정리해 한글 글꼴명으로 매핑."""
    name = re.sub(r"^[A-Z]{6}\+", "", (pdf_font or "").strip())
    base = re.sub(r"[-,_](Bold|Regular|Italic|Medium|Light|Semibold|ExtraBold|MT|PS).*$", "", name, flags=re.IGNORECASE)
    key = re.sub(r"[\s_-]+", "", base).lower()
    if key in FONT_NAME_MAP:
        return FONT_NAME_MAP[key]
    for k, v in FONT_NAME_MAP.items():
        if k in key:
            return v
    return base or "함초롬돋움"


def build_style_injection_plan(style_summary: list[dict[str, Any]] | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """기본 header.xml 뒤에 자동 주입할 charPr / paraPr ID 계획표와 프롬프트 안내 텍스트 생성."""
    base_header_str, _ = load_base_xml_parts()
    root = etree.fromstring(base_header_str.encode("utf-8"))

    char_ids = [int(el.get("id", "0")) for el in root.iter() if _local(el.tag) == "charPr" and (el.get("id") or "").isdigit()]
    para_ids = [int(el.get("id", "0")) for el in root.iter() if _local(el.tag) == "paraPr" and (el.get("id") or "").isdigit()]
    next_char_id = (max(char_ids) + 1) if char_ids else 10
    next_para_id = (max(para_ids) + 1) if para_ids else 21

    char_plan: list[dict[str, Any]] = []
    seen_keys: set[tuple] = set()
    for st in (style_summary or [])[:20]:
        fname = clean_font_name(st.get("font", ""))
        height = int(st.get("height_hwpunit", round(float(st.get("size_pt", 10.0)) * 100)))
        bold = bool(st.get("bold", False))
        italic = bool(st.get("italic", False))
        color = st.get("color", "#000000")
        key = (fname, height, bold, italic, color)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        char_plan.append(
            {
                "id": next_char_id,
                "font": fname,
                "size_pt": round(height / 100.0, 1),
                "height": height,
                "bold": bold,
                "italic": italic,
                "color": color,
                "char_count": st.get("char_count", 0),
            }
        )
        next_char_id += 1

    para_plan: list[dict[str, Any]] = []
    for align, ls, desc in PARA_PRESETS:
        para_plan.append({"id": next_para_id, "align": align, "lineSpacing": ls, "desc": desc})
        next_para_id += 1

    lines = ["## 자동 등록된 문서 실측 스타일 ID 표 (반드시 이 ID들을 우선 사용하세요 — M4-a/M4-b 핵심)"]
    lines.append("### 글자 모양 (`charPrIDRef`)")
    for cp in char_plan:
        bi = ("Bold " if cp["bold"] else "") + ("Italic " if cp["italic"] else "")
        lines.append(
            f"- `charPrIDRef=\"{cp['id']}\"` : `{cp['font']}` {cp['size_pt']}pt {bi or 'Regular'} {cp['color']} (원문 {cp['char_count']}자)"
        )
    lines.append("\n### 문단 모양 (`paraPrIDRef`)")
    for pp in para_plan:
        lines.append(f"- `paraPrIDRef=\"{pp['id']}\"` : {pp['desc']}")

    return char_plan, para_plan, "\n".join(lines)


def inject_styles_into_header(h_root: etree._Element, style_summary: list[dict[str, Any]] | None) -> None:
    """header.xml에 문서 실측 글꼴·charPr·paraPr을 OWPML 규격에 맞춰 자동 주입."""
    char_plan, para_plan, _ = build_style_injection_plan(style_summary)

    # 1) fontfaces에 고유 글꼴 추가 (7개 언어 목록 모두 동일 id로 동기화)
    fontfaces = [el for el in h_root.iter() if _local(el.tag) == "fontface"]
    font_name_to_id: dict[str, str] = {}
    if fontfaces:
        hangul_ff = fontfaces[0]
        for f_el in hangul_ff:
            if _local(f_el.tag) == "font":
                font_name_to_id[f_el.get("face", "")] = f_el.get("id", "0")
        template_font = next((f for f in hangul_ff if _local(f.tag) == "font"), None)
        next_fid = max((int(f.get("id", "0")) for f in hangul_ff if _local(f.tag) == "font" and (f.get("id") or "").isdigit()), default=1) + 1

        for cp in char_plan:
            fname = cp["font"]
            if fname not in font_name_to_id and template_font is not None:
                fid_str = str(next_fid)
                font_name_to_id[fname] = fid_str
                for ff in fontfaces:
                    nf = copy.deepcopy(template_font)
                    nf.set("id", fid_str)
                    nf.set("face", fname)
                    ff.append(nf)
                next_fid += 1

    # 2) charProperties에 실측 charPr 추가
    char_props = next((el for el in h_root.iter() if _local(el.tag) == "charProperties"), None)
    if char_props is not None:
        base_cp = next((c for c in char_props if _local(c.tag) == "charPr" and c.get("id") == "0"), None)
        if base_cp is not None:
            for cp in char_plan:
                nc = copy.deepcopy(base_cp)
                nc.set("id", str(cp["id"]))
                nc.set("height", str(cp["height"]))
                nc.set("textColor", cp["color"])
                fid = font_name_to_id.get(cp["font"], "0")
                fref = next((c for c in nc if _local(c.tag) == "fontRef"), None)
                if fref is not None:
                    for lang_attr in ("hangul", "latin", "hanja", "japanese", "other", "symbol", "user"):
                        fref.set(lang_attr, fid)
                # bold / italic 태그는 offset 뒤, underline 앞에 삽입
                ul_idx = next((idx for idx, c in enumerate(nc) if _local(c.tag) == "underline"), len(nc))
                if cp["italic"]:
                    nc.insert(ul_idx, etree.Element(HH_NS + "italic"))
                if cp["bold"]:
                    nc.insert(ul_idx, etree.Element(HH_NS + "bold"))
                char_props.append(nc)

    # 3) paraProperties에 정렬·줄간격 프리셋 paraPr 추가
    para_props = next((el for el in h_root.iter() if _local(el.tag) == "paraProperties"), None)
    if para_props is not None:
        base_pp = next((p for p in para_props if _local(p.tag) == "paraPr" and p.get("id") == "0"), None)
        if base_pp is not None:
            for pp in para_plan:
                np_el = copy.deepcopy(base_pp)
                np_el.set("id", str(pp["id"]))
                align_el = next((c for c in np_el if _local(c.tag) == "align"), None)
                if align_el is not None:
                    align_el.set("horizontal", pp["align"])
                for ls_el in np_el.iter():
                    if _local(ls_el.tag) == "lineSpacing":
                        ls_el.set("type", "PERCENT")
                        ls_el.set("value", str(pp["lineSpacing"]))
                para_props.append(np_el)

    _fix_header_counts(h_root)

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / "tools"
BASE_TEMPLATE_HWPX = REPO_ROOT / "eval" / "tests" / "test_metrics.hwpx"

if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))
from pack_hwpx import pack as pack_hwpx_dir  # noqa: E402

XML_DECL = b'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'


def _local(tag) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def load_base_xml_parts() -> tuple[str, str]:
    """기준 HWPX 템플릿에서 원본 header.xml, section0.xml 문자열을 읽어 반환."""
    with zipfile.ZipFile(BASE_TEMPLATE_HWPX, "r") as z:
        header = z.read("Contents/header.xml").decode("utf-8")
        section0 = z.read("Contents/section0.xml").decode("utf-8")
    return header, section0


def summarize_base_header() -> str:
    """프롬프트 컨텍스트용: 기본 템플릿 header.xml의 네임스페이스와 기본 정의 ID 요약."""
    header_str, _ = load_base_xml_parts()
    root = etree.fromstring(header_str.encode("utf-8"))
    ns_attrs = " ".join(f'xmlns:{k}="{v}"' for k, v in root.nsmap.items() if k)

    def _ids(list_tag: str, item_tag: str) -> list[str]:
        for el in root.iter():
            if _local(el.tag) == list_tag:
                return [c.get("id", "?") for c in el if _local(c.tag) == item_tag]
        return []

    return (
        f"- 루트 네임스페이스: `<hh:head version=\"1.5\" secCnt=\"1\" {ns_attrs}>`\n"
        f"- 기본 `borderFill` id 목록: {', '.join(_ids('borderFills', 'borderFill'))} (1부터 시작)\n"
        f"- 기본 `charPr` id 목록: {', '.join(_ids('charProperties', 'charPr'))}\n"
        f"- 기본 `paraPr` id 목록: {', '.join(_ids('paraProperties', 'paraPr'))}\n"
        f"- 기본 `style` id 목록: {', '.join(_ids('styles', 'style'))}"
    )


def _strip_code_fence(s: str) -> str:
    s = s.strip()
    m = re.match(r"^```(?:xml)?\s*\n(.*?)\n```\s*$", s, flags=re.DOTALL | re.IGNORECASE)
    return m.group(1).strip() if m else s


def extract_xml_blocks(llm_text: str) -> tuple[str | None, str | None]:
    """LLM 응답에서 header.xml, section0.xml 추출.
    우선순위:
      1) <reasoning>...</reasoning> 제거 후 <header_xml>, <section0_xml> 추출
      2) ```xml ... ``` 블록 중 <hh:head> / <hs:sec> 루트 태그로 판별
    """
    cleaned = re.sub(r"<reasoning>.*?</reasoning>", "", llm_text, flags=re.DOTALL | re.IGNORECASE)
    h_match = re.search(r"<header_xml>(.*?)</header_xml>", cleaned, flags=re.DOTALL | re.IGNORECASE)
    s_match = re.search(r"<section0_xml>(.*?)</section0_xml>", cleaned, flags=re.DOTALL | re.IGNORECASE)
    header_xml = _strip_code_fence(h_match.group(1)) if h_match else None
    section_xml = _strip_code_fence(s_match.group(1)) if s_match else None

    if header_xml is None or section_xml is None:
        fences = re.findall(r"```(?:xml)?\s*\n(.*?)\n```", cleaned, flags=re.DOTALL | re.IGNORECASE)
        for blk in fences:
            blk_s = blk.strip()
            if header_xml is None and "<hh:head" in blk_s:
                header_xml = blk_s
            elif section_xml is None and "<hs:sec" in blk_s:
                section_xml = blk_s

    return header_xml, section_xml


def _fix_header_counts(root: etree._Element) -> None:
    """header.xml의 itemCnt / fontCnt를 실제 자식 수와 자동 일치시킴."""
    count_tags = {
        "borderFills": "itemCnt",
        "charProperties": "itemCnt",
        "tabProperties": "itemCnt",
        "numberings": "itemCnt",
        "paraProperties": "itemCnt",
        "styles": "itemCnt",
        "fontface": "fontCnt",
    }
    for el in root.iter():
        lname = _local(el.tag)
        if lname in count_tags:
            attr = count_tags[lname]
            el.set(attr, str(len(list(el))))


def _clear_linesegarray(root: etree._Element) -> None:
    """section0.xml의 모든 linesegarray 자식을 비워 한글이 줄 배치를 재계산하도록 유도."""
    for el in root.iter():
        if _local(el.tag) == "linesegarray":
            for child in list(el):
                el.remove(child)


def _strip_comments(root: etree._Element) -> None:
    """한글이 싫어하는 XML 주석 제거."""
    for el in list(root.iter(etree.Comment)):
        parent = el.getparent()
        if parent is not None:
            parent.remove(el)


def _sanitize_section_xml(
    s_root: etree._Element,
    page_size_hwpunit: tuple[int, int] | None = None,
) -> None:
    """LLM이 생성한 section0.xml의 OWPML 필수 보일러플레이트(secPr, colPr, p 속성)를
    한글 2024 정상 템플릿 기준으로 안전 보정하여 M0 통과율을 높임."""
    _strip_comments(s_root)
    _clear_linesegarray(s_root)

    # 1) 모든 <hp:p> 필수 속성 보정 및 환각 속성 제거
    allowed_p_attrs = {"id", "paraPrIDRef", "styleIDRef", "pageBreak", "columnBreak", "merged"}
    for i, el in enumerate(s_root.iter()):
        if _local(el.tag) == "p":
            for k in list(el.attrib):
                if k not in allowed_p_attrs:
                    del el.attrib[k]
            for k, v in (
                ("id", "3121190098" if i == 0 else "0"),
                ("paraPrIDRef", "0"),
                ("styleIDRef", "0"),
                ("pageBreak", "0"),
                ("columnBreak", "0"),
                ("merged", "0"),
            ):
                if k not in el.attrib:
                    el.set(k, v)

    # 2) <hp:secPr>와 <hp:colPr>을 정상 템플릿 기반으로 보정 (용지 크기·방향·여백·단 수만 LLM 값 반영)
    _, base_sec_str = load_base_xml_parts()
    base_sec = etree.fromstring(base_sec_str.encode("utf-8"))
    base_secpr = next((el for el in base_sec.iter() if _local(el.tag) == "secPr"), None)
    base_colpr = next((el for el in base_sec.iter() if _local(el.tag) == "colPr"), None)

    llm_secpr = next((el for el in s_root.iter() if _local(el.tag) == "secPr"), None)
    if llm_secpr is not None and base_secpr is not None:
        llm_pagepr = next((el for el in llm_secpr.iter() if _local(el.tag) == "pagePr"), None)
        base_pagepr = next((el for el in base_secpr.iter() if _local(el.tag) == "pagePr"), None)
        if llm_pagepr is not None and base_pagepr is not None:
            if page_size_hwpunit is not None:
                w_val, h_val = page_size_hwpunit
                is_landscape = w_val > h_val
            else:
                w_str, h_str = llm_pagepr.get("width"), llm_pagepr.get("height")
                w_val = int(w_str) if (w_str and w_str.isdigit()) else int(base_pagepr.get("width", "59528"))
                h_val = int(h_str) if (h_str and h_str.isdigit()) else int(base_pagepr.get("height", "84186"))
                land = (llm_pagepr.get("landscape") or "").upper()
                is_landscape = (w_val > h_val) or (land in ("NARROWLY", "1", "LANDSCAPE", "TRUE"))
            # 한글 HWPX 규칙: width/height는 세로 기준(짧은변×긴변)으로 두고,
            # 가로 용지는 landscape="NARROWLY", 세로 용지는 landscape="WIDELY"
            base_pagepr.set("landscape", "NARROWLY" if is_landscape else "WIDELY")
            base_pagepr.set("width", str(min(w_val, h_val)))
            base_pagepr.set("height", str(max(w_val, h_val)))
            llm_margin = next((el for el in llm_pagepr.iter() if _local(el.tag) == "margin"), None)
            base_margin = next((el for el in base_pagepr.iter() if _local(el.tag) == "margin"), None)
            if llm_margin is not None and base_margin is not None:
                for m_attr in ("left", "right", "top", "bottom", "header", "footer", "gutter"):
                    val = llm_margin.get(m_attr)
                    if val and val.isdigit():
                        base_margin.set(m_attr, val)
        parent = llm_secpr.getparent()
        if parent is not None:
            idx = list(parent).index(llm_secpr)
            parent.remove(llm_secpr)
            parent.insert(idx, base_secpr)

    llm_colpr = next((el for el in s_root.iter() if _local(el.tag) == "colPr"), None)
    if llm_colpr is not None and base_colpr is not None:
        cc = llm_colpr.get("colCount")
        if cc and cc.isdigit() and int(cc) >= 1:
            base_colpr.set("colCount", cc)
        sg = llm_colpr.get("sameGap")
        if sg and sg.isdigit():
            base_colpr.set("sameGap", sg)
        parent = llm_colpr.getparent()
        if parent is not None:
            idx = list(parent).index(llm_colpr)
            parent.remove(llm_colpr)
            parent.insert(idx, base_colpr)


def validate_and_normalize_xml(
    header_xml: str | None,
    section_xml: str | None,
    page_size_hwpunit: tuple[int, int] | None = None,
    style_summary: list[dict[str, Any]] | None = None,
) -> tuple[bytes, bytes]:
    """XML 파싱·검증 및 자동 보정. 실패 시 ValueError(구체적 오류 메시지) 발생."""
    if not section_xml:
        raise ValueError(
            "응답에서 <section0_xml>...</section0_xml> (또는 <hs:sec> XML 블록)을 찾지 못했습니다."
        )

    errors: list[str] = []
    base_header, _ = load_base_xml_parts()
    header_src = header_xml if header_xml else base_header

    h_root = None
    try:
        h_root = etree.fromstring(header_src.encode("utf-8"))
        if _local(h_root.tag) != "head":
            errors.append(f"header.xml 루트 태그가 hh:head가 아닙니다: {h_root.tag}")
        else:
            if not header_xml:
                inject_styles_into_header(h_root, style_summary)
            else:
                _fix_header_counts(h_root)
    except etree.XMLSyntaxError as ex:
        errors.append(f"header.xml XML 문법 오류: {ex}")

    s_root = None
    try:
        s_root = etree.fromstring(section_xml.encode("utf-8"))
        if _local(s_root.tag) != "sec":
            errors.append(f"section0.xml 루트 태그가 hs:sec가 아닙니다: {s_root.tag}")
        else:
            _sanitize_section_xml(s_root, page_size_hwpunit=page_size_hwpunit)
    except etree.XMLSyntaxError as ex:
        errors.append(f"section0.xml XML 문법 오류: {ex}")

    if errors:
        raise ValueError("\n".join(errors))

    h_bytes = XML_DECL + b"\n" + etree.tostring(h_root, encoding="utf-8", xml_declaration=False)
    s_bytes = XML_DECL + b"\n" + etree.tostring(s_root, encoding="utf-8", xml_declaration=False)
    return h_bytes, s_bytes


def _register_figures_in_manifest(work_dir: Path, figures: list[dict[str, Any]]) -> None:
    """크롭된 PNG 이미지를 BinData/에 복사하고 Contents/content.hpf manifest에 등록."""
    if not figures:
        return
    hpf_path = work_dir / "Contents" / "content.hpf"
    if not hpf_path.is_file():
        return
    root = etree.fromstring(hpf_path.read_bytes())
    manifest = next((el for el in root.iter() if _local(el.tag) == "manifest"), None)
    if manifest is None:
        return

    ns = root.tag.split("}")[0] + "}" if "}" in root.tag else ""
    bindata_dir = work_dir / "BinData"
    bindata_dir.mkdir(parents=True, exist_ok=True)

    existing_hrefs = {el.get("href") for el in manifest}
    for i, fg in enumerate(figures):
        src = Path(fg["path"])
        if not src.is_file():
            continue
        dst_name = fg["filename"]
        shutil.copy2(src, bindata_dir / dst_name)
        href = f"BinData/{dst_name}"
        if href not in existing_hrefs:
            item_id = Path(dst_name).stem
            el = etree.SubElement(manifest, f"{ns}item")
            el.set("id", item_id)
            el.set("href", href)
            el.set("media-type", "image/png")
            el.set("isEmbeded", "1")
            existing_hrefs.add(href)

    hpf_path.write_bytes(XML_DECL + b"\n" + etree.tostring(root, encoding="utf-8", xml_declaration=False))


def build_hwpx_from_llm_output(
    llm_text: str,
    out_hwpx: Path,
    figures: list[dict[str, Any]] | None = None,
    page_size_hwpunit: tuple[int, int] | None = None,
    style_summary: list[dict[str, Any]] | None = None,
) -> Path:
    """LLM 출력 텍스트 → XML 검증/보정 → 정상 HWPX 파일 생성."""
    header_xml, section_xml = extract_xml_blocks(llm_text)
    h_bytes, s_bytes = validate_and_normalize_xml(
        header_xml,
        section_xml,
        page_size_hwpunit=page_size_hwpunit,
        style_summary=style_summary,
    )

    out_hwpx = Path(out_hwpx).resolve()
    out_hwpx.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="hwpx_build_") as tmp:
        work = Path(tmp)
        with zipfile.ZipFile(BASE_TEMPLATE_HWPX, "r") as z:
            z.extractall(work)

        (work / "Contents" / "header.xml").write_bytes(h_bytes)
        (work / "Contents" / "section0.xml").write_bytes(s_bytes)
        if figures:
            _register_figures_in_manifest(work, figures)

        pack_hwpx_dir(work, out_hwpx)

    return out_hwpx
