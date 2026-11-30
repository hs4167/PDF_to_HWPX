"""[2번] CoT 등 프롬프트 엔지니어링 템플릿 세트 (Ablation 비교용)

지원 모드 (--prompt):
  - direct        : v0. 단순 프롬프트 (비교용 Baseline)
  - cot           : v1. Structured CoT (골격 → 스타일 사전 → 계층/배치 → XML)
  - cot_ocr       : v2. CoT + Upstage OCR / PyMuPDF 하이브리드 컨텍스트
  - cot_ocr_rules : v3. v2 + 핵심 HWPX XML 규칙(docs/hwpx xml rule.md 요약) 포함
"""
from __future__ import annotations

from hwpx_packager import build_style_injection_plan, load_base_xml_parts, summarize_base_header

OUTPUT_FORMAT_INSTRUCTION = """
## 출력 형식 (반드시 준수)
- `header.xml`은 기본 템플릿(46KB)을 그대로 재사용하므로 **전체를 다시 출력하지 말고 `<header_xml>`을 생략**하세요.
- `section0.xml`만 `<section0_xml>` 태그 안에 완전한 XML로 출력하세요. (기본 템플릿의 `charPr` id 0~9, `paraPr` id 0~20, `borderFill` id 1~2를 그대로 참조하세요.)

<section0_xml>
<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>
<hs:sec xmlns:ha="http://www.hancom.co.kr/hwpml/2011/app" xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" xmlns:hp10="http://www.hancom.co.kr/hwpml/2016/paragraph" xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" xmlns:hc="http://www.hancom.co.kr/hwpml/2011/core" xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head" xmlns:hhs="http://www.hancom.co.kr/hwpml/2011/history" xmlns:hm="http://www.hancom.co.kr/hwpml/2011/master-page" xmlns:hpf="http://www.hancom.co.kr/schema/2011/hpf" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf/" xmlns:ooxmlchart="http://www.hancom.co.kr/hwpml/2016/ooxmlchart" xmlns:hwpunitchar="http://www.hancom.co.kr/hwpml/2016/HwpUnitChar" xmlns:epub="http://www.idpf.org/2007/ops" xmlns:config="urn:oasis:names:tc:opendocument:xmlns:config:1.0">
  ...
</hs:sec>
</section0_xml>
""".strip()


CORE_HWPX_RULES = """
## 핵심 HWPX(OWPML) XML 규칙 (M0 열림 보장 필수)
1. **단위 (HWPUNIT)**: 1pt = 100 (`height="1000"` = 10pt), 1mm ≈ 283.46 (`A4 = 59528 × 84186`).
2. **네임스페이스**: `header.xml`(`<hh:head>`)과 `section0.xml`(`<hs:sec>`) 모두 기본 템플릿의 15개 네임스페이스를 빠짐없이 루트에 선언하세요.
3. **header.xml 순서 고정**:
   `refList` 자식 순서: `fontfaces → borderFills → charProperties → tabProperties → numberings → paraProperties → styles`
   - `borderFill`, `numbering`의 id는 **1부터**, 나머지(`charPr`, `paraPr`, `style`)는 **0부터** 순차 부여.
   - `charPr` 자식 순서: `fontRef → ratio → spacing → relSz → offset → underline → strikeout → outline → shadow`
   - `paraPr` 자식 순서: `align → heading → breakSetting → autoSpacing → switch(margin + lineSpacing) → border`
   - 새 서식을 추가할 때는 기본 템플릿의 기존 id는 유지하고 목록 맨 끝에 새 id를 추가하세요.
4. **section0.xml 첫 문단 규칙**:
   - 첫 `<hp:p>`의 첫 `<hp:run>` 안에 반드시 `<hp:secPr>`(용지·여백·쪽테두리)와 `<hp:ctrl><hp:colPr .../></hp:ctrl>`(단 설정)을 넣습니다.
   - 실제 본문 텍스트는 두 번째 `<hp:run>`부터 작성합니다.
   - 두 번째 문단(`<hp:p>`)부터는 `secPr` 없이 `<hp:run charPrIDRef="..."><hp:t>...</hp:t></hp:run>`만 작성합니다.
5. **줄 배치(`linesegarray`)**:
   - `<hp:linesegarray/>`는 비워두거나 생략하세요. 한글이 열 때 자동으로 줄바꿈과 세로 위치를 재계산합니다.
6. **줄바꿈과 쪽 나눔**:
   - 문단 나눔(Enter): 새 `<hp:p>`
   - 같은 문단 내 줄바꿈(Shift+Enter): `<hp:t>` 안에 `<hp:lineBreak/>`
   - 강제 쪽 나눔(Ctrl+Enter): 새 `<hp:p pageBreak="1">`
7. **수식 (`hp:equation`)**:
   - 수식은 일반 텍스트로 쓰지 말고 반드시 `<hp:equation version="Equation Version 60" baseUnit="1000" textColor="#000000" font="HancomEQN" lineMode="CHAR" baseLine="66" numberingType="EQUATION">` 내부 `<hp:script>`에 한글 수식 문법(`over`, `sqrt`, `^`, `_`, `LEFT (`, `RIGHT )`, `LEQ`, `neq`, `INF`, `TIMES`, `CDOT` 등)으로 작성하세요.
   - 한글 수식 덩어리 주의: `x^2+1`은 x^(2+1)이 되므로 `x^{2} + 1`처럼 중괄호/공백으로 경계를 명확히 적으세요.
   - XML 특수문자(`<`, `>`, `&`)는 `&lt;`, `&gt;`, `&amp;`로 이스케이프하세요.
8. **표 (`hp:tbl`) 및 글상자 (`hp:rect` + `hp:drawText`) — 정확한 OWPML 필수 구조**:
   - XML 주석(`<!-- ... -->`)은 절대 넣지 마세요.
   - `<hp:p>` 속성은 반드시 `id="0" paraPrIDRef="..." styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"`만 사용하세요(임의 속성 금지).
   - 표는 아래 정상 OWPML 스니펫 구조를 정확히 따르세요 (`treatAsChar="1"`, `hp:sz`, `hp:pos`, `hp:outMargin`, `hp:inMargin`, `hp:tr > hp:tc > hp:subList > hp:p`, `hp:cellAddr`, `hp:cellSpan`, `hp:cellSz`, `hp:cellMargin`):
     ```xml
     <hp:tbl id="1000001" zOrder="0" numberingType="TABLE" textWrap="TOP_AND_BOTTOM" textFlow="BOTH_SIDES" lock="0" dropcapstyle="None" pageBreak="CELL" repeatHeader="1" rowCnt="2" colCnt="2" cellSpacing="0" borderFillIDRef="2" noAdjust="0">
       <hp:sz width="40000" widthRelTo="ABSOLUTE" height="4000" heightRelTo="ABSOLUTE" protect="0"/>
       <hp:pos treatAsChar="1" affectLSpacing="0" flowWithText="1" allowOverlap="0" holdAnchorAndSO="0" vertRelTo="PARA" horzRelTo="COLUMN" vertAlign="TOP" horzAlign="LEFT" vertOffset="0" horzOffset="0"/>
       <hp:outMargin left="141" right="141" top="141" bottom="141"/>
       <hp:inMargin left="510" right="510" top="141" bottom="141"/>
       <hp:tr>
         <hp:tc name="" header="0" hasMargin="0" protect="0" editable="0" dirty="0" borderFillIDRef="2">
           <hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" vertAlign="CENTER" linkListIDRef="0" linkListNextIDRef="0" textWidth="0" textHeight="0" hasTextRef="0" hasNumRef="0">
             <hp:p id="0" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">
               <hp:run charPrIDRef="0"><hp:t>셀 내용</hp:t></hp:run>
             </hp:p>
           </hp:subList>
           <hp:cellAddr colAddr="0" rowAddr="0"/>
           <hp:cellSpan colSpan="1" rowSpan="1"/>
           <hp:cellSz width="20000" height="2000"/>
           <hp:cellMargin left="510" right="510" top="141" bottom="141"/>
         </hp:tc>
       </hp:tr>
     </hp:tbl>
     ```
   - 병합으로 가려진 셀은 생략하고, 남은 셀의 `colAddr`/`rowAddr`/`colSpan`/`rowSpan`을 정확히 맞추세요.
""".strip()


COT_STEPS_GUIDE = """
## 단계별 사고 과정 (Chain-of-Thought)
XML을 바로 쓰지 말고, 먼저 `<reasoning>...</reasoning>` 태그 안에서 아래 4단계를 순서대로 분석한 뒤 XML을 생성하세요.

1. **[1단계: 문서 골격 & 다단 분석]**
   - 페이지 크기(mm → HWPUNIT), 상하좌우 여백, 1단/2단 여부(`colCount`, `sameGap`), 머리말·꼬리말·쪽번호 유무를 수치로 정리.
2. **[2단계: 스타일 사전(Style-First) 설계 — M4-a / M4-b 최적화]**
   - 문서에서 반복되는 글자 모양(제목, 소제목, 본문, 표 헤더, 표 본문, 강조/굵게/밑줄 등)과 문단 모양(정렬, 줄간격%, 들여쓰기, 문단 앞뒤 간격)을 최소 개수의 공유 스타일(`charPr`, `paraPr`)로 군집화하고 ID 표를 먼저 확정.
   - 같은 역할의 문단은 반드시 **동일한 `paraPrIDRef`와 `charPrIDRef`를 재사용** (문단마다 중복 정의 금지).
3. **[3단계: 계층 구조 & 편집 반응(M3 / M6) 배치 판단]**
   - 각 블록이 본문 소속인지, 표 셀(`cell`)·글상자(`textbox`)·머리말/꼬리말 소속인지 계층을 명시.
   - **배치 판단 기준(M6 핵심)**: 앞 문단에 문장이 추가될 때 함께 자연스럽게 아래로 밀려야 하는 본문·표·수식은 흐름 배치(`treatAsChar="1"` 또는 일반 `<hp:p>` 흐름)로 두고, 용지 특정 좌표에 고정된 장식선/독립 글상자만 고정 배치(`treatAsChar="0"`, `PAPER` 기준 좌표)로 지정.
4. **[4단계: 비텍스트·수식 체크리스트 — M2 / M7 최적화]**
   - 표의 행/열 수, `colSpan`/`rowSpan`, 열 너비 합이 본문 폭과 맞는지 검산.
   - 수식은 일반 문자가 아닌 `<hp:equation>`으로, 특수문자 XML 이스케이프 여부 점검.
   - 모든 `<hp:linesegarray/>`를 비웠는지, `header.xml`의 모든 `IDRef`가 실제 정의된 ID인지 최종 검증.
""".strip()


def build_prompts(
    mode: str,
    ocr_context: str | None = None,
    include_base_header_xml: bool = False,
    style_summary: list[dict] | None = None,
    page_count: int | None = None,
) -> tuple[str, str]:
    """선택한 프롬프트 모드에 따라 (system_prompt, user_prompt) 반환."""
    if mode not in {"direct", "direct_ocr", "cot", "cot_ocr", "cot_ocr_rules"}:
        raise ValueError(f"지원하지 않는 prompt mode: {mode}")

    base_summary = summarize_base_header()
    base_header_xml, _ = load_base_xml_parts()
    _, _, injected_style_guide = build_style_injection_plan(style_summary)

    system_parts = [
        "당신은 한국어 PDF 문서를 원본과 동일한 모양의 **편집 가능한 HWPX(OWPML) XML**로 복원하는 전문가입니다.",
        "목표는 4가지(내용·계층·스타일·배치)를 모두 정확히 복원하고, 한글(Hancom Office)에서 오류 없이 열리는 유효한 XML을 생성하는 것입니다.",
    ]
    if mode == "cot_ocr_rules":
        system_parts.append(CORE_HWPX_RULES)
    system_parts.append(OUTPUT_FORMAT_INSTRUCTION)
    system_prompt = "\n\n".join(system_parts)

    user_parts = [
        "첨부된 PDF 페이지 이미지를 분석하여 원본과 최대한 동일한 편집 가능한 HWPX의 `section0.xml`을 작성하세요.",
        f"## 기본 템플릿 요약\n{base_summary}",
        injected_style_guide,
    ]
    if page_count is not None:
        user_parts.append(
            f"## 쪽 수 및 세로 위치 정밀 매칭 조건 (매우 중요 — M1/M5 밀림 방지)\n"
            f"- 원본 입력 PDF는 정확히 **{page_count}쪽**입니다. 내용이 다음 쪽으로 넘치지 않게 하되, "
            f"반대로 지나치게 위로 압축되지 않도록 **PyMuPDF 스팬의 실제 y좌표(mm)와 상단 여백, 표 전체 높이를 정확히 맞춰** "
            f"줄간격(`paraPrIDRef` 145~160% 기본, 좁은 곳만 125~130%)과 표 행 높이(`cellSz height`)를 계산하세요."
        )

    if include_base_header_xml:
        user_parts.append(
            "## 참고: 기본 템플릿 `header.xml` (이 구조를 유지하면서 필요한 `charPr`/`paraPr`/`borderFill`만 끝에 추가하세요)\n"
            f"```xml\n{base_header_xml}\n```"
        )

    if mode in {"direct_ocr", "cot_ocr", "cot_ocr_rules"} and ocr_context:
        user_parts.append(
            "## 외부 OCR (Upstage Document Parse) + PyMuPDF 정밀 추출 결과\n"
            "아래의 텍스트·글꼴·크기·좌표·표 HTML 구조는 실제 PDF에서 추출한 근거 데이터입니다. "
            "글자 오타 방지(M1), 정확한 스타일 정의(M4), 표 병합 구조(M7)에 적극 활용하세요.\n\n"
            f"{ocr_context}"
        )

    if mode in {"cot", "cot_ocr", "cot_ocr_rules"}:
        user_parts.append(COT_STEPS_GUIDE)

    user_prompt = "\n\n".join(user_parts)
    return system_prompt, user_prompt


def build_refine_prompt(prev_output: str, error_message: str) -> str:
    """XML 파싱 실패 또는 한글 열기 실패 시 Self-Refine용 수정 프롬프트 생성."""
    return (
        "직전에 생성한 HWPX XML을 검증/빌드하는 과정에서 아래 오류가 발생했습니다.\n\n"
        f"### 오류 내용\n```\n{error_message}\n```\n\n"
        "### 수정 지침\n"
        "1. 위 오류의 원인을 `<reasoning>`에서 짧게 진단하세요.\n"
        "2. 특수문자(`&`, `<`, `>`), 닫히지 않은 태그, 누락된 네임스페이스, 잘못된 IDRef를 모두 바로잡으세요.\n"
        "3. 수정된 완전한 `<header_xml>`(변경 시)과 `<section0_xml>`을 다시 출력하세요.\n\n"
        f"### 직전 출력 (앞부분 발췌)\n```\n{prev_output[:6000]}\n```"
    )
