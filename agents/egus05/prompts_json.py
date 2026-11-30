"""[Phase 3 & 4] 2-Pass 역할 분리 JSON 프롬프트 + JSON 패치형 ReAct 프롬프트

구성:
  1. build_pass1_skeleton_prompt() : [Pass 1] 용지·단 수·단 나눔 지점·영역별 역할(본문/단일표/장식표/차트/글상자)만 결정
  2. build_pass2_content_prompt()  : [Pass 2] Pass 1 골격 + 벡터 기하(병합표·장식표·크롭차트·수식bbox)를 바탕으로
                                     완전한 중간 JSON 생성 (표 쪼개짐 방지, 장식표 1×2 구현, 표 셀 안 차트 삽입, flow/fixed 혼합)
  3. build_json_prompts()          : 단일 패스 JSON 프롬프트 (기존 호환 + Phase 1~3 규칙 반영)
  4. build_json_patch_react_prompt(): [Phase 4] 전체 JSON 재작성 대신 레이아웃 파라미터 패치만 생성
  5. build_json_react_prompt()     : 전체 JSON 재작성형 ReAct (기존 호환)
"""
from __future__ import annotations

import json
from typing import Any

from hwpx_packager import clean_font_name

PASS1_SYSTEM_PROMPT = """
당신은 한국어 PDF 문서의 **문서 골격과 영역 역할만 빠르게 설계하는 레이아웃 아키텍트**입니다.
본문 글자를 전부 적지 말고, 아래 JSON 형식의 **구조 설계서(Pass 1 Skeleton)**만 출력하세요.

```json
{
  "page": {
    "width": 210.0,
    "height": 297.0,
    "margin": { "top": 15.0, "bottom": 15.0, "left": 20.0, "right": 20.0, "header": 8.0, "footer": 8.0 }
  },
  "columns": { "count": 1, "gap": 0.0 },
  "column_break_before_text": "2단 문서에서 오른쪽 단의 첫 문장 앞부분 (1단이면 null)",
  "regions": [
    { "order": 1, "role": "decorative_table | single_table | flow_paragraph | textbox | line | picture", "summary": "영역 요약", "source_id": "T_p1_0 / DECO_p1_0 / vec_chart_p1_0.png 등" }
  ],
  "style_groups": [
    { "role": "title | heading | body | table_header | table_cell | caption", "char_id": "c0", "align": "left|center|right|justify", "lineSpacing": 150 }
  ]
}
```

### 판단 원칙
1. **병합 표 유지**: 벡터 기하 분석기가 이미 1개로 병합한 표(`T_p1_0` 등)는 절대 여러 표로 쪼개지 말고 `single_table` 1개로 지정하세요.
2. **한글 장식 표 인식**: 파란 번호 박스(`Ⅰ 추진 목적` 등), 상단 배너, `<보기>` 1칸 박스는 `flow_paragraph`가 아니라 `decorative_table`(1×2 또는 1×1 표)로 지정하세요.
3. **차트·그림 영역**: 크롭된 차트 파일(`vec_chart_*.png` / `local_fig_*.png`)이 표 우측 병합 셀 안에 있다면, 그 표의 셀 안에 `picture`로 삽입할 계획을 명시하고 차트 라벨을 텍스트로 중복 작성하지 마세요.
4. **2단 문서 단 나눔**: `columns.count == 2`이면 오른쪽 단이 시작되는 첫 텍스트를 `column_break_before_text`에 정확히 적으세요.
""".strip()


JSON_SYSTEM_PROMPT = """
당신은 한국어 PDF 문서를 원본과 동일한 모양의 **편집 가능한 문서 구조(JSON)**로 복원하는 전문가입니다.
XML을 직접 작성할 필요가 없습니다. 아래 JSON 스키마에 맞춰 내용·계층·스타일·배치·실측 좌표(mm)를 정확히 생성하세요.

## 출력 형식
1. `<reasoning>...</reasoning>` 안에서 4단계(① 용지·여백·단 나눔 ② 공유 스타일 사전 ③ 단일 표·장식 표·차트 그림·흐름/고정 배치 ④ 수식·병합 검산)를 간결히 정리하세요.
2. 이어서 ```json ... ``` 블록 안에 유효한 JSON 하나만 출력하세요.

## 중간 산출물 JSON 규격 (단위: 길이·좌표 mm, 글자 크기 pt)
```json
{
  "version": "0.1",
  "page": {
    "width": 210.0,
    "height": 297.0,
    "margin": { "top": 15.0, "bottom": 15.0, "left": 20.0, "right": 20.0, "header": 10.0, "footer": 10.0 }
  },
  "header": { "applyPageType": "BOTH", "text": "(선택) 머리말 텍스트" },
  "footer": { "applyPageType": "BOTH", "text": "(선택) 꼬리말 텍스트" },
  "pageNumber": { "pos": "BOTTOM_CENTER", "formatType": "DIGIT", "sideChar": "-" },
  "styles": {
    "char": [
      { "id": "c0", "font": "함초롬바탕", "size": 10.0, "bold": false, "italic": false, "underline": false, "strike": false, "superscript": false, "subscript": false, "color": "#000000" }
    ],
    "para": [
      { "id": "p0", "align": "justify", "lineSpacing": 160, "indentLeft": 0, "indentFirst": 0, "spaceBefore": 0, "spaceAfter": 0 }
    ]
  },
  "sections": [
    {
      "columns": { "count": 1, "gap": 4.0, "colLine": { "type": "SOLID", "width": "0.12 mm", "color": "#000000" } },
      "blocks": [
        {
          "type": "paragraph",
          "paraStyle": "p0",
          "pageBreakBefore": false,
          "columnBreakBefore": false,
          "runs": [
            { "text": "일반 텍스트", "charStyle": "c0" },
            { "equation": "{a} over {b}", "charStyle": "c0", "eq_id": "EQ_p1_0" },
            { "control": "lineBreak" }
          ]
        },
        {
          "type": "table",
          "placement": "flow",
          "borderStyle": "solid",
          "colWidths": [40.0, 65.0, 65.0],
          "rows": [
            {
              "height": 10.0,
              "cells": [
                {
                  "rowSpan": 1, "colSpan": 1, "fillColor": "#0070C0", "borderStyle": "bottom_only",
                  "blocks": [
                    { "type": "paragraph", "paraStyle": "p0", "runs": [{"text": "제목", "charStyle": "c0"}] }
                  ]
                },
                {
                  "rowSpan": 1, "colSpan": 2,
                  "blocks": [
                    { "type": "image", "src": "vec_chart_p1_0.png", "placement": "flow", "bbox": {"page": 1, "x": 180.0, "y": 70.0, "w": 60.0, "h": 45.0} }
                  ]
                }
              ]
            }
          ]
        },
        {
          "type": "textbox",
          "placement": "fixed",
          "bbox": { "page": 1, "x": 20.0, "y": 25.0, "w": 170.0, "h": 18.0 },
          "border": { "width": 0.12, "color": "#000000" },
          "blocks": []
        },
        {
          "type": "shape",
          "shapeType": "line",
          "placement": "fixed",
          "bbox": { "page": 1, "x": 20.0, "y": 45.0, "w": 170.0, "h": 0.0 },
          "line": { "width": 0.12, "color": "#000000" }
        }
      ]
    }
  ]
}
```

## 핵심 복원 규칙 (M1~M7 동시 최적화)
1. **단일 표 유지 (M7 TEDS 핵심)**:
   - 벡터 분석기가 1개로 병합한 양식 표(예: 이력서 전체 표)는 **절대 여러 표로 쪼개지 말고 하나의 `table`**로 작성하세요.
   - `colWidths`와 `rows[].height`는 벡터 분석기가 측정한 실측값(mm)을 그대로 사용하세요.
2. **장식 표 / 번호 박스 구현 (`M1` 삽입오류 방지 + `M7`)**:
   - 파란 번호 박스 + 밑줄 제목(`DECO_*` 후보)이나 상단 배너, `<보기>` 1칸 상자는 일반 문단이 아니라 **`1×2` 또는 `1×1` `table`** (`borderStyle: "none"` 또는 `"bottom_only"`, 번호 칸 `fillColor`)로 작성하세요.
3. **크롭된 그림 / 벡터 차트 삽입 (`M7` SSIM + `M1` 환각 제거)**:
   - 크롭된 그림/차트 파일(`vec_chart_*.png`, `local_fig_*.png`)이 있으면 **반드시 `{"type": "image", "src": "파일명", "placement": "flow"|"fixed", "bbox": ...}`**로 삽입하세요.
   - 차트가 표의 우측 병합 셀 안에 속하면(`inside_table=...`) **그 표 셀의 `blocks` 안에 `{"type": "image", ...}`를 넣고**, 차트 라벨 텍스트는 절대 글자로 적지 마세요.
4. **흐름(`flow`) vs 고정(`fixed`) 배치 원칙 (`M5` + `M7` 우선 확보)**:
   - **표(이력서 양식, 보고서 통계 표), 글상자(`textbox`), 독립 구분선(`line`), 차트 그림(`image`)**은 벡터 분석기 실측 `bbox`(`x`, `y`, `w`, `h` mm)를 그대로 넣은 **`placement: "fixed"`**를 우선 사용하세요.
   - **일반 본문 문단과 장식 표(`1×2` 번호 박스)**는 자연스러운 흐름(`flow`)으로 두세요.
5. **2단 문서 단 나눔 (`columnBreakBefore`) & 다중 페이지 쪽 나눔 (`pageBreakBefore`)**:
   - `columns.count == 2`이면 왼쪽 단의 마지막 블록 다음(오른쪽 단 첫 블록)에 반드시 `"columnBreakBefore": true`를 넣으세요.
   - **2쪽 이상 문서에서는 2쪽(및 이후 각 쪽)이 시작되는 첫 블록에 반드시 `"pageBreakBefore": true`를 넣으세요.** (빠뜨리면 2쪽의 `fixed` 요소가 1쪽에 겹쳐 그려집니다!)
6. **수식 (`M2`)**:
   - 수식은 절대 일반 텍스트로 적지 말고 문단 `runs` 안의 `{"equation": "...", "charStyle": "..."}`로 작성하세요.
   - 감지된 PDF 수식 목록(`EQ_p1_0` 등)과 대응되면 `"eq_id": "EQ_p1_0"` 또는 `"bbox": {"w": ..., "h": ...}`를 함께 적으면 실측 크기가 정확히 반영됩니다.
   - 한글 수식 덩어리 주의: `x^{2} + 1`, `{a} over {b}`, `LEFT { a _{n} RIGHT }`, `SUM _{n=1} ^{INF}`, `LEQ`, `neq`처럼 경계를 명확히 적으세요.
7. **스타일 공유 (`M4-a`, `M4-b`)**:
   - `styles.char`에는 실측 글꼴·크기·굵기·밑줄(`/U` 표시된 스팬은 `underline: true`)·색상을 대표 4~8개로 정의하고, `styles.para`는 한글 표준 `lineSpacing`(120, 130, 140, 150, 160 등)으로 대표 3~5개를 정의해 일관되게 재사용하세요.
""".strip()


def _char_candidates_from_ocr(ocr_data: dict[str, Any]) -> list[dict[str, Any]]:
    pm = ocr_data["pymupdf"]
    out = []
    for i, st in enumerate(pm.get("style_summary", [])[:15]):
        out.append(
            {
                "id": f"c{i}",
                "font": clean_font_name(st["font"]),
                "size": st["size_pt"],
                "bold": st["bold"],
                "italic": st["italic"],
                "color": st["color"],
                "chars": st["char_count"],
            }
        )
    return out


def build_pass1_skeleton_prompt(
    ocr_data: dict[str, Any],
    ocr_context: str | None,
) -> tuple[str, str]:
    """[Phase 3 - Pass 1] 골격·단 나눔·영역 역할 분류 전용 경량 프롬프트."""
    pm = ocr_data["pymupdf"]
    p0 = pm["pages"][0]
    user_parts = [
        "첨부된 PDF 페이지 이미지와 벡터 기하 분석 결과를 보고 **문서 골격과 영역 역할(Pass 1 Skeleton JSON)**만 설계하세요.",
        f"## 문서 기본 정보\n- 총 쪽 수: **{pm['page_count']}쪽**\n- 용지 크기: `width={p0['width_mm']}mm`, `height={p0['height_mm']}mm`",
        "## 실측 글자 스타일 후보\n```json\n"
        + json.dumps(_char_candidates_from_ocr(ocr_data)[:10], ensure_ascii=False, indent=2)
        + "\n```",
    ]
    if ocr_context:
        user_parts.append(ocr_context[:14000])
    return PASS1_SYSTEM_PROMPT, "\n\n".join(user_parts)


def build_pass2_content_prompt(
    ocr_data: dict[str, Any],
    ocr_context: str | None,
    pass1_skeleton: dict[str, Any],
) -> tuple[str, str]:
    """[Phase 3 - Pass 2] Pass 1 골격을 고정 근거로 삼아 전체 중간 JSON 생성."""
    sys_p, base_user = build_json_prompts(ocr_data=ocr_data, ocr_context=ocr_context)
    pass1_block = (
        "## [Pass 1 확정 골격 설계서] — 반드시 이 단 수, 단 나눔 지점, 영역 역할(단일 표/장식 표/차트)을 따르세요\n"
        "```json\n"
        + json.dumps(pass1_skeleton, ensure_ascii=False, indent=2)
        + "\n```"
    )
    return sys_p, pass1_block + "\n\n" + base_user


def build_json_prompts(
    ocr_data: dict[str, Any],
    ocr_context: str | None,
    no_cot: bool = False,
) -> tuple[str, str]:
    pm = ocr_data["pymupdf"]
    p0 = pm["pages"][0]

    user_parts = [
        "첨부된 PDF 페이지 이미지와 아래 실측 데이터를 바탕으로 완전한 중간 산출물 JSON(`page`, `styles`, `sections`)을 생성하세요.",
        f"## 문서 기본 정보\n- 총 쪽 수: **{pm['page_count']}쪽**\n- 용지 크기: `width={p0['width_mm']}mm`, `height={p0['height_mm']}mm`",
        "## PyMuPDF 실측 글자 스타일 후보 (`styles.char`에 그대로 사용하세요)\n```json\n"
        + json.dumps(_char_candidates_from_ocr(ocr_data), ensure_ascii=False, indent=2)
        + "\n```",
    ]
    if ocr_context:
        user_parts.append(ocr_context)

    sys_p = JSON_SYSTEM_PROMPT
    if no_cot:
        sys_p = sys_p.replace(
            "1. `<reasoning>...</reasoning>` 안에서 4단계(① 용지·여백·단 나눔 ② 공유 스타일 사전 ③ 단일 표·장식 표·차트 그림·흐름/고정 배치 ④ 수식·병합 검산)를 간결히 정리하세요.\n"
            "2. 이어서 ```json ... ``` 블록 안에 유효한 JSON 하나만 출력하세요.",
            "불필요한 `<reasoning>` 설명 없이 즉시 ```json ... ``` 블록 안에 유효한 JSON 하나만 출력하세요.",
        )
    return sys_p, "\n\n".join(user_parts)


def _summarize_blocks_for_patch(doc: dict[str, Any]) -> str:
    """패치형 ReAct용: 현재 JSON의 페이지 여백·스타일·블록 인덱스 요약표 생성."""
    lines = [
        f"- 현재 `page.margin`: {json.dumps((doc.get('page') or {}).get('margin', {}), ensure_ascii=False)}",
        f"- 현재 `columns`: {json.dumps(((doc.get('sections') or [{}])[0]).get('columns', {}), ensure_ascii=False)}",
        f"- 현재 `styles.para`: {json.dumps((doc.get('styles') or {}).get('para', []), ensure_ascii=False)}",
        "- 현재 `sections[0].blocks` 목록 (index: type | placement | paraStyle | break | 요약):",
    ]
    blocks = ((doc.get("sections") or [{}])[0]).get("blocks") or []
    tbl_ord = 0
    for idx, b in enumerate(blocks):
        bt = b.get("type", "paragraph")
        pl = b.get("placement", "flow")
        ps = b.get("paraStyle", "-")
        br = []
        if b.get("columnBreakBefore"):
            br.append("colBreak")
        if b.get("pageBreakBefore"):
            br.append("pageBreak")
        br_s = ",".join(br) or "-"
        if bt == "paragraph":
            txt = "".join(r.get("text", "[EQ]") for r in (b.get("runs") or []))[:30]
            lines.append(f"  [{idx}] para | ps={ps} | {br_s} | \"{txt}\"")
        elif bt == "table":
            r_cnt = len(b.get("rows") or [])
            c_cnt = len(b.get("colWidths") or [])
            lines.append(f"  [{idx}] table#{tbl_ord} ({r_cnt}×{c_cnt}) | {pl} | {br_s} | bbox={b.get('bbox')}")
            tbl_ord += 1
        else:
            lines.append(f"  [{idx}] {bt} | {pl} | {br_s} | bbox={b.get('bbox')}")
    return "\n".join(lines)


def build_json_patch_react_prompt(
    feedback_report: str,
    prev_json_doc: dict[str, Any],
    round_idx: int,
    n_input_pages: int,
    n_pred_pages: int,
) -> tuple[str, str]:
    """[Phase 4] JSON 전체 재작성 대신 레이아웃 파라미터 패치만 생성하는 경량 ReAct 프롬프트."""
    sys_p = (
        "당신은 PDF→HWPX 레이아웃 미세 보정 전문가입니다. "
        "기존 JSON의 텍스트·수식·표 내용은 건드리지 않고, **레이아웃 파라미터 수정 패치(JSON)**만 출력하세요."
    )
    user_p = (
        f"## ReAct 파라미터 패치 보정 (Round {round_idx})\n"
        f"첨부 이미지 중 **앞의 {n_input_pages}장은 원본 입력 PDF**, **뒤의 {n_pred_pages}장은 현재 HWPX의 렌더링 결과**입니다.\n\n"
        f"### Observation (정량 비교: 쪽 수 · 픽셀 SSIM · 단별 점유율 · 앵커 |dy|)\n{feedback_report}\n\n"
        f"### 현재 JSON 레이아웃 요약\n{_summarize_blocks_for_patch(prev_json_doc)}\n\n"
        "### 변화량 민감도 & 보정 산수 예시 (과보정 방지)\n"
        "- **단위 감각**: 10pt 본문 1줄(줄간격 160%) ≈ **5.6mm**. `lineSpacing`을 10%(예: 160→150) 바꾸면 10줄당 약 **3.5mm** 이동합니다.\n"
        "- **여백 이동**: `margin_delta.top: +5.0` → 첫 줄부터 본문 전체가 **+5.0mm 아래로** 이동합니다.\n"
        "- **예시 A (전반적으로 위로 올라감, `dy=-8mm`, 쪽 넘침 없음)**: `{\"margin_delta\": {\"top\": 5.0}, \"para_updates\": {\"p0\": {\"lineSpacing\": 165}}}`\n"
        "- **예시 B (쪽 넘침 + 아래로 밀림, `쪽=2/1`, `dy=+12mm`)**: `{\"margin_delta\": {\"top\": -3.0, \"bottom\": -3.0}, \"para_updates\": {\"p0\": {\"lineSpacing\": 145}}, \"table_row_height_scale\": {\"0\": 0.9}}`\n\n"
        "### 출력 형식 (반드시 아래 패치 스키마의 부분집합만 ```json ... ```으로 출력)\n"
        "```json\n"
        "{\n"
        "  \"margin_delta\": { \"top\": 0.0, \"bottom\": 0.0, \"left\": 0.0, \"right\": 0.0 },\n"
        "  \"columns_update\": { \"count\": 2, \"gap\": 8.0 },\n"
        "  \"para_updates\": { \"p0\": { \"lineSpacing\": 150, \"spaceBefore\": 0.0, \"spaceAfter\": 1.0 } },\n"
        "  \"table_row_height_scale\": { \"0\": 1.1 },\n"
        "  \"block_updates\": [ { \"index\": 10, \"columnBreakBefore\": true } ],\n"
        "  \"fixed_bbox_updates\": [ { \"index\": 3, \"x\": 20.0, \"y\": 45.0, \"w\": 170.0, \"h\": 20.0 } ]\n"
        "}\n"
        "```\n"
        "- 수정이 필요한 키만 포함하세요. (예: 쪽 넘침이면 `margin_delta.top/bottom` 음수, `para_updates`의 `lineSpacing` 축소, `table_row_height_scale` < 1.0)\n"
        "- 먼저 `<reasoning>`에서 원인과 수치 보정 근거를 3줄 이내로 쓰고 바로 패치 JSON을 출력하세요."
    )
    return sys_p, user_p


def build_json_react_prompt(
    feedback_report: str,
    prev_json_doc: dict[str, Any],
    round_idx: int,
    n_input_pages: int,
    n_pred_pages: int,
) -> str:
    """전체 JSON 재작성형 ReAct (구조 누락 등 대규모 수정이 필요할 때 사용)."""
    return (
        f"## ReAct 시각·좌표 자기 피드백 (Round {round_idx})\n"
        f"첨부 이미지 중 **앞의 {n_input_pages}장은 원본 입력 PDF**, **뒤의 {n_pred_pages}장은 직전 JSON으로 생성한 HWPX의 렌더링 결과**입니다.\n\n"
        f"### Observation (입력 PDF vs 예측 PDF 정량 비교)\n{feedback_report}\n\n"
        "### 수정 지침 (민감도 참고: 10pt 1줄≈5.6mm, lineSpacing 10% 변경≈10줄당 3.5mm)\n"
        "1. `page.margin` (`top`, `left`, `right`, `bottom`)을 위 오차(mm)만큼 정확히 보정하세요. (예: `dy=-6mm`면 `margin.top`을 `+5mm` 내외로 올림)\n"
        "2. 앵커 문장의 `dy`가 음수(위로 올라감)면 `styles.para[].lineSpacing`·`spaceBefore`·`spaceAfter` 또는 표 `rows[].height`를 키우고, 양수/쪽 넘침이면 줄이세요.\n"
        "3. `fixed` 요소(`textbox`, `shape`, `image`)의 `bbox`(`x`, `y`, `w`, `h` mm)를 실측에 맞게 보정하세요.\n"
        "4. 수정된 전체 JSON을 ```json ... ``` 블록으로 출력하세요.\n\n"
        "### 직전 JSON\n```json\n"
        + json.dumps(prev_json_doc, ensure_ascii=False, indent=2)[:24000]
        + "\n```"
    )
