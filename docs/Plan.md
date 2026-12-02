# HWPX 복원 프로젝트 확정 사항

작성: 2026-11-02 · 수정: 2026-11-22 · 원본: Claude Docs "HWPX 복원 프로젝트 확정 사항" (이 파일은 복사본, 2026-11-19 수정분까지 원본과 동일, 2026-11-22 수정분은 이 파일에만 반영)

## 1. Task

| 항목 | 내용 |
| --- | --- |
| 입력 | 한글로 만든 문서의 PDF |
| 출력 | 편집 가능한 HWPX |
| 목표 | 4가지 구성 요소(내용·계층·스타일·배치)를 모두 복원 |

## 2. 시스템 파이프라인

1. PDF → 레이아웃 분석, OCR
2. 중간 산출물 작성 (LLM)
3. 매핑 도구가 중간 산출물 → HWPX 작성 (규칙 기반)
4. 자기 피드백: 예측 HWPX를 한글로 PDF 내보내기 → 입력 PDF와 비교해 수정 (정답 미사용)
5. 평가: 실험이 끝난 뒤 정답 HWPX 기준으로 M0~M7 채점 (별도 단계)

### 실행과 평가의 분리

- 실행(1~4단계)의 입력은 **PDF만**. 정답 HWPX와 평가 지표는 실행 중 사용 금지
- 평가 지표(M0~M7)는 피드백으로 쓰지 않음. 실행 환경(정답 없음)과 평가 환경(정답 있음)이 다르기 때문
- 자기 피드백은 입력 PDF와 예측 PDF를 비교한 대리 신호만 사용 (텍스트 레이어의 글자·글꼴·크기·좌표, 픽셀 비교 등)

### 중간 산출물 (JSON)

- 형식: **JSON으로 강제**. 아래 스키마로 검증하고, 실패하면 매핑 도구가 오류를 반환
- 용어는 문서 유형이 아니라 **한글 레이아웃 기본 요소** 기준
- 단위: 길이·좌표 mm (용지 왼쪽 위 기준), 글자 크기 pt
- 스타일 공유: 글자·문단 모양은 `styles`에 한 번 정의하고, 블록과 글자 조각은 `id`로 참조
- **수식은 한글 수식 문법으로 작성** (2026-11-22): 평가(M2)가 한글 수식 기준이므로 LaTeX를 쓰지 않고 한글 수식 스크립트(공식 문서 「한글 문서 파일 형식 – 수식」 rev 1.3)를 그대로 받아 `<hp:script>`에 넣음. LLM용 설명에 덩어리 규칙(`x^2+1` = x의 (2+1)제곱 등, `hwpx xml rule.md` 3.9)을 반드시 포함

| 층 | 내용 |
| --- | --- |
| 문서 골격 | 용지, 여백, 다단, 머리말·꼬리말, 쪽 번호 |
| 블록 | 문단, 글상자, 표(셀 병합), 그림, 수식, 개요 번호 |
| 글자 조각 | 글자 + 글자 단위 스타일 (굵게, 기울임, 밑줄, 취소선) |
| 배치 | 흐름 / 글자처럼 취급 / 용지 기준 고정 |
| 위치 | bbox 좌표 |

**스키마 v0.2 설계 방향** (2026-11-22 결정, 표·그림 실험 후 확정 예정)

- **한글이 저장하는 트리 그대로**: 문서 → 설정(용지·여백·단) / 머리말·꼬리말·쪽 번호 / 본문 문단[] → 문단 안 조각[](글자·수식·표·그림·도형·글상자·줄바꿈·탭) → 표 → 행 → 칸 → 문단[], 글상자 → 문단[] (재귀)
  - 머리말·꼬리말·쪽 번호는 실제로는 첫 문단의 컨트롤이지만 JSON에서는 문서 바로 아래에 두고 매핑 도구가 내려 줌
  - 표·그림·수식은 문단과 형제가 아니라 문단 안 조각 (v0.1에서 가장 크게 바뀌는 부분). 위치가 고정된 개체는 바로 앞 문단에 붙임
  - 단·쪽은 트리 마디가 아님: 문단은 읽는 순서대로 나열
- **스타일은 먼저 정의하고 번호로 참조**: 한글의 header(정의) → section(참조) 순서와 같음. 요소마다 직접 적으면 비슷한 모양이 여러 개 생겨 M4-b가 떨어짐. 참조 대상을 글자·문단 모양에 더해 칸 모양(테두리·배경·세로 정렬·안쪽 여백), 선·채우기 모양으로 넓힘. PDF 텍스트 레이어의 글꼴·크기·색으로 스타일 후보를 먼저 모으는 2단계 생성을 권장
- **이름 있는 문단 스타일** (2026-11-25): 같은 역할의 문단(제목, 본문, 표 내용 등)은 같은 para 스타일에 `name`(+ 대표 글자 모양 `charStyle`)을 붙여 한글 스타일 목록에 등록. 모든 문단이 "바탕글"에 직접 서식만 바뀐 문서는 스타일 편집이 안 되므로 편집 가능성 목표에 어긋남. PDF에는 스타일 이름이 없어 이름은 LLM이 역할에 맞게 붙임 (평가 M4는 이름이 아니라 모양 정의로 비교하므로 점수에는 영향 없음)
- **공간 정보는 적용 값과 참고 값을 나눔**
  - 적용 값(매핑 도구가 XML에 넣음): 칸 크기, 그림·도형·글상자 크기, 고정 개체 위치, 문단 여백·들여쓰기·간격
  - 참고 값(선택, XML에 넣지 않음): 흐르는 요소의 bbox. 자기 피드백 비교용
- 표 실험 결과 반영 (`hwpx xml rule.md` 3.11): 열 너비 목록 대신 칸마다 크기, 병합으로 가려진 칸은 생략, 맞닿은 칸 테두리는 양쪽에 같은 값, 캡션은 표 개체 안 문단 + 자동 번호

**스키마 v0.1**

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "HWPX 중간 산출물",
  "type": "object",
  "required": ["version", "page", "styles", "sections"],
  "additionalProperties": false,
  "properties": {
    "version": { "const": "0.1" },
    "page": {
      "type": "object",
      "required": ["width", "height", "margin"],
      "additionalProperties": false,
      "properties": {
        "width":  { "type": "number" },
        "height": { "type": "number" },
        "margin": {
          "type": "object",
          "required": ["top", "bottom", "left", "right", "header", "footer"],
          "additionalProperties": false,
          "properties": {
            "top": { "type": "number" }, "bottom": { "type": "number" },
            "left": { "type": "number" }, "right": { "type": "number" },
            "header": { "type": "number" }, "footer": { "type": "number" }
          }
        }
      }
    },
    "header": { "$ref": "#/$defs/blockList" },
    "footer": { "$ref": "#/$defs/blockList" },
    "pageNumber": {
      "type": "object",
      "required": ["position"],
      "additionalProperties": false,
      "properties": {
        "position": { "enum": ["top-left", "top-center", "top-right", "bottom-left", "bottom-center", "bottom-right"] },
        "format": { "type": "string", "description": "예: \"- {n} -\"" }
      }
    },
    "styles": {
      "type": "object",
      "required": ["char", "para"],
      "additionalProperties": false,
      "properties": {
        "char": { "type": "array", "items": { "$ref": "#/$defs/charStyle" } },
        "para": { "type": "array", "items": { "$ref": "#/$defs/paraStyle" } }
      }
    },
    "sections": { "type": "array", "minItems": 1, "items": { "$ref": "#/$defs/section" } }
  },
  "$defs": {
    "id": { "type": "string", "pattern": "^[A-Za-z0-9_-]+$" },
    "bbox": {
      "type": "object",
      "required": ["page", "x", "y", "w", "h"],
      "additionalProperties": false,
      "properties": {
        "page": { "type": "integer", "minimum": 1 },
        "x": { "type": "number" }, "y": { "type": "number" },
        "w": { "type": "number", "minimum": 0 }, "h": { "type": "number", "minimum": 0 }
      }
    },
    "placement": {
      "enum": ["flow", "inline", "fixed"],
      "description": "flow: 문단 흐름 / inline: 글자처럼 취급 / fixed: 용지 기준 고정"
    },
    "fixedNeedsBbox": {
      "if": { "properties": { "placement": { "const": "fixed" } }, "required": ["placement"] },
      "then": { "required": ["bbox"] }
    },
    "charStyle": {
      "type": "object",
      "required": ["id", "font", "size"],
      "additionalProperties": false,
      "properties": {
        "id": { "$ref": "#/$defs/id" },
        "font": { "type": "string" },
        "size": { "type": "number" },
        "bold": { "type": "boolean", "default": false },
        "italic": { "type": "boolean", "default": false },
        "underline": { "type": "boolean", "default": false },
        "strike": { "type": "boolean", "default": false },
        "color": { "type": "string", "pattern": "^#[0-9A-Fa-f]{6}$", "default": "#000000" }
      }
    },
    "paraStyle": {
      "type": "object",
      "required": ["id", "align", "lineSpacing"],
      "additionalProperties": false,
      "properties": {
        "id": { "$ref": "#/$defs/id" },
        "align": { "enum": ["left", "center", "right", "justify"] },
        "lineSpacing": { "type": "number", "description": "%" },
        "indentLeft": { "type": "number", "default": 0 },
        "indentFirst": { "type": "number", "default": 0 },
        "spaceBefore": { "type": "number", "default": 0 },
        "spaceAfter": { "type": "number", "default": 0 }
      }
    },
    "section": {
      "type": "object",
      "required": ["columns", "blocks"],
      "additionalProperties": false,
      "properties": {
        "columns": {
          "type": "object",
          "required": ["count"],
          "additionalProperties": false,
          "properties": {
            "count": { "type": "integer", "minimum": 1 },
            "gap": { "type": "number" }
          }
        },
        "blocks": { "$ref": "#/$defs/blockList" }
      }
    },
    "blockList": { "type": "array", "items": { "$ref": "#/$defs/block" } },
    "block": {
      "oneOf": [
        { "$ref": "#/$defs/paragraph" },
        { "$ref": "#/$defs/equation" },
        { "$ref": "#/$defs/textbox" },
        { "$ref": "#/$defs/table" },
        { "$ref": "#/$defs/image" },
        { "$ref": "#/$defs/shape" }
      ]
    },
    "run": {
      "oneOf": [
        {
          "type": "object", "required": ["text", "charStyle"], "additionalProperties": false,
          "properties": { "text": { "type": "string" }, "charStyle": { "$ref": "#/$defs/id" } }
        },
        {
          "type": "object", "required": ["equation", "charStyle"], "additionalProperties": false,
          "properties": { "equation": { "type": "string", "description": "한글 수식 스크립트" }, "charStyle": { "$ref": "#/$defs/id" } }
        },
        {
          "type": "object", "required": ["control"], "additionalProperties": false,
          "properties": { "control": { "enum": ["lineBreak", "tab"] } }
        }
      ]
    },
    "paragraph": {
      "type": "object",
      "required": ["type", "id", "paraStyle", "runs"],
      "additionalProperties": false,
      "properties": {
        "type": { "const": "paragraph" },
        "id": { "$ref": "#/$defs/id" },
        "paraStyle": { "$ref": "#/$defs/id" },
        "outlineLevel": { "type": "integer", "minimum": 1, "maximum": 10 },
        "pageBreakBefore": { "type": "boolean", "default": false },
        "bbox": { "$ref": "#/$defs/bbox" },
        "runs": { "type": "array", "items": { "$ref": "#/$defs/run" } }
      }
    },
    "equation": {
      "type": "object",
      "required": ["type", "id", "script", "charStyle", "placement"],
      "additionalProperties": false,
      "allOf": [{ "$ref": "#/$defs/fixedNeedsBbox" }],
      "properties": {
        "type": { "const": "equation" },
        "id": { "$ref": "#/$defs/id" },
        "script": { "type": "string", "description": "한글 수식 스크립트" },
        "charStyle": { "$ref": "#/$defs/id" },
        "placement": { "$ref": "#/$defs/placement" },
        "bbox": { "$ref": "#/$defs/bbox" }
      }
    },
    "textbox": {
      "type": "object",
      "required": ["type", "id", "placement", "blocks"],
      "additionalProperties": false,
      "allOf": [{ "$ref": "#/$defs/fixedNeedsBbox" }],
      "properties": {
        "type": { "const": "textbox" },
        "id": { "$ref": "#/$defs/id" },
        "placement": { "$ref": "#/$defs/placement" },
        "bbox": { "$ref": "#/$defs/bbox" },
        "border": {
          "type": "object", "additionalProperties": false,
          "properties": { "width": { "type": "number" }, "color": { "type": "string" } }
        },
        "padding": { "type": "number", "default": 1 },
        "blocks": { "$ref": "#/$defs/blockList" }
      }
    },
    "table": {
      "type": "object",
      "required": ["type", "id", "placement", "colWidths", "rows"],
      "additionalProperties": false,
      "allOf": [{ "$ref": "#/$defs/fixedNeedsBbox" }],
      "properties": {
        "type": { "const": "table" },
        "id": { "$ref": "#/$defs/id" },
        "placement": { "$ref": "#/$defs/placement" },
        "bbox": { "$ref": "#/$defs/bbox" },
        "colWidths": { "type": "array", "items": { "type": "number" } },
        "rows": {
          "type": "array",
          "items": {
            "type": "object",
            "required": ["cells"],
            "additionalProperties": false,
            "properties": {
              "height": { "type": "number" },
              "cells": {
                "type": "array",
                "description": "병합으로 가려진 칸은 생략",
                "items": {
                  "type": "object",
                  "required": ["blocks"],
                  "additionalProperties": false,
                  "properties": {
                    "rowSpan": { "type": "integer", "minimum": 1, "default": 1 },
                    "colSpan": { "type": "integer", "minimum": 1, "default": 1 },
                    "blocks": { "$ref": "#/$defs/blockList" }
                  }
                }
              }
            }
          }
        }
      }
    },
    "image": {
      "type": "object",
      "required": ["type", "id", "kind", "src", "placement", "bbox"],
      "additionalProperties": false,
      "properties": {
        "type": { "const": "image" },
        "id": { "$ref": "#/$defs/id" },
        "kind": { "enum": ["picture", "graph"] },
        "src": { "type": "string", "description": "원본에서 잘라낸 이미지 파일 경로" },
        "placement": { "$ref": "#/$defs/placement" },
        "bbox": { "$ref": "#/$defs/bbox" }
      }
    },
    "shape": {
      "type": "object",
      "required": ["type", "id", "shapeType", "placement", "bbox"],
      "additionalProperties": false,
      "properties": {
        "type": { "const": "shape" },
        "id": { "$ref": "#/$defs/id" },
        "shapeType": { "enum": ["line", "rect", "ellipse"] },
        "placement": { "$ref": "#/$defs/placement" },
        "bbox": { "$ref": "#/$defs/bbox" },
        "line": {
          "type": "object", "additionalProperties": false,
          "properties": { "width": { "type": "number" }, "color": { "type": "string" } }
        }
      }
    }
  }
}
```

- **줄 배치(linesegarray)는 계산하지 않음**: 매핑 도구는 모든 문단에 빈 `<hp:linesegarray/>`를 넣거나 태그를 빼고, 줄바꿈 위치는 한글이 다시 계산하도록 맡김 (2026-11-07 실험으로 확인, 표·2단·글상자·수식 문서는 추가 확인 필요)
- LLM용 Markdown: 기본 요소의 의미와 사용 조건만 설명 (XML 규칙 미포함)
- 비교 대상(baseline): LLM이 HWPX를 직접 작성하는 방식

## 3. 데이터셋

- 51개 문서 (유형별 10개 + 수식 시험지 exam_10). 문서별 **평가 쪽은 1~2쪽**: exam·paper는 원본에서 고른 쪽, legal·resume·report는 문서 전체 (`data/split.json`의 `pages`)
- **정답**: 원본 HWPX 전체를 그대로 사용 (쪽을 잘라내면 마지막 쪽 전용 양식이 겹치는 등 문서가 바뀌므로 자르지 않음)
- **입력**: 정답을 한글로 PDF 저장한 뒤 평가 쪽만 잘라낸 PDF
- **평가**: 평가 쪽만 비교 (예측 k번째 쪽 ↔ 정답 `pages[k]`쪽)
- 파일 이름: `{유형}_{번호}` (유형 = exam, paper, legal, resume, report / 번호 = 0~9)
- 정답과 예측은 같은 한글 버전, 같은 DPI로 렌더링
- **기준 렌더링 환경**: Windows, 한글 2024 (13.0.0.645, 본인 연구실 PC), **DPI 300 고정**
- **정답 렌더링** (실험 전 1회, `render_gt.py`): 한글 자동화(HwpAutomation, Windows COM)의 다른 이름으로 저장(SaveAs PDF)으로 정답 전체를 PDF로 저장 (2026-11-19, 인쇄 방식 PrintToPDF에서 변경) → PyMuPDF로 평가 쪽만 300 DPI PNG. 결과는 `data/gt/{문서}/full.pdf`, `render/page_k.png`, `meta.json`, 입력은 `data/inputs/{문서}.pdf`. 자동 실행에는 한컴 보안 모듈 등록 필요 (레지스트리 값 이름 = `RegisterModule` 두 번째 인자)
- **분할**: 개발용 10개 = 각 유형의 `_0`, `_5` / 평가용 41개 = 나머지
  - 문서 단위로 분할 (한 문서의 2쪽은 같은 쪽에 둠)
  - 실험·튜닝은 개발용으로만 진행. 평가용은 실험 전에 고정하고 최종 평가에서 한 번만 사용
  - 예외: 시험지는 `exam_0`에 수식이 없어 `exam_1`(수식 522개), `exam_5`로 선정 (`exam_0`은 평가용)

| 문서 유형 | 주요 요소 |
| --- | --- |
| 시험지 | 수식, 도형, 기호 |
| 한글 논문 | 2단 배치, 사진 |
| 법률 문서 | 복잡한 텍스트 배치, 기호 |
| 개인 이력서 | 표 양식 기반 배치, 사진 |
| 사내 결과 보고서 | 표, 수치, 그래프 |

## 4. 평가

### 4.1 짝짓기: 구역 기반

- **정답 구역 생성**: Design2Code 방식을 따라 정답 HWPX의 요소마다 색을 다르게 바꿔 렌더링하고, 색으로 요소별 구역을 추출 (별도의 라벨링 모델은 쓰지 않음)
- 예측 렌더링에 같은 구역을 적용하고, 구역 안에 들어온 예측 요소들로 구역 단위 채점
- **구역 밖 예측 요소** = 어떤 정답 구역과도 겹치지 않는 예측 요소 (환각 요소). 4.3의 규칙으로 감점
- **배정 규칙** (`match.py`, 2026-11-27 글자 우선으로 변경): LLM 문서는 글자는 정확하고 위치가 밀리는 일이 많아, IoU로 짝지으면 위치 오차가 이웃 구역과의 엇갈림으로 번져 M1·M3·M4까지 감점됨. 내용으로 짝짓고 위치 오차는 M5·M6·M7에서만 감점
  1. **글자 요소** (문단·수식): 정답(평가 쪽에 보이는 것)과 예측의 글자를 문서 순서대로 이어 붙여 한 번에 맞댐 (문단 = 공백 뺀 글자, 수식 = VisualString 토큰). 예측 요소의 글자가 절반 이상 맞대어지면 가장 많이 맞대어진 정답 요소에 배정. 순서를 지키므로 반복 글자도 구별되고 구역마다 좋은 상대를 골라 가는 부풀림이 없음. 쪽을 넘쳐 안 보이는 예측도 맞대기에 넣음
  2. **개체·그릇**: (a) 표·칸·글상자·머리말 등은 안 글자 요소의 짝을 따라감 (같은 종류 가장 가까운 정답 조상에 글자 수만큼 표) (b) 글자 없는 칸은 짝지어진 표 안 같은 (행, 열) (c) 나머지(그림·선·빈 도형·글자 없는 문단)는 같은 종류끼리 중심 거리 1:1 (헝가리안), 70mm 넘거나 다른 쪽이면 짝 없음
  - 위치만으로 다시 짝짓는 3순위는 두지 않음: 글자가 있는데 1에서 짝을 못 찾은 요소는 짝 없음 (환각이 위치로 숨지 않게). 대가: 절반 이상 틀린 문단은 누락 + 환각으로 이중 감점 (스캔 문서를 다룰 때 재검토)
  - 짝 없는 예측: 평가 쪽에 보이면 구역 밖(분모에 들어감), 안 보이면 제외. 한 정답 구역에 예측 여러 개 배정 가능 (문단 쪼개기는 지표에서 거의 감점되지 않는 구멍으로 남음, dev 결과 보고 판단)
  - 지표 공식은 그대로. 예전 IoU 방식은 `match_iou`(비교용, `match.py --iou`)로 남김
  - 확인: 개발용 10개 정답 vs 정답 모든 지표 1.0, 자기 자신과 다르게 짝지어진 요소 0 (편집본 포함). 구역을 아래로 8mm 밀면 IoU 방식은 M1 0.000~0.905·M3 0.200~0.667, 글자 우선은 M1·M3 1.000이고 M5만 감소
- 이전 규칙 (2026-11-27까지): 예측 요소마다 IoU가 가장 큰 정답 구역에 배정 (같으면 더 작은 구역), 안 겹치면 구역 밖, 그릇에 다른 종류가 배정되면 그릇 안 같은 종류 구역으로 옮김 (2026-11-17)
  - 수식은 글 안에 있든 따로 있든 수식 요소. 수식을 일반 글자로 쓰면 M1·M2 모두 감점 (편집 가능성을 중시)

**정답 구역 생성** (구현·검증 완료)

- **평가 요소** (`hwpx_parse.py`): 문단, 수식, 글상자, 사각형, 타원, 선, 그림, 표, 셀, 머리말·꼬리말, 각주·미주. 요소마다 소속(담고 있는 그릇)을 기록
  - 글자가 없는 빈 문단은 요소에서 뺌 (렌더링되지 않아 구역이 없음). 그 문단에 붙은 개체는 바깥 그릇 소속
- **색칠** (`colorize.py`): 요소마다 다른 색을 넣은 HWPX를 만듦. 색만 바꾸고 줄 배치는 그대로 (아래 표)
- **구역 추출** (`zones.py`): 색칠본을 한글로 PDF 한 번 저장 → PDF에 벡터로 남은 색 값(글자 조각·면·선)을 요소 색과 정확히 비교 → 요소별·쪽별 감싸는 상자 (`zonemap.py`로 한 번에). 색이 정확히 다르기만 하면 되므로 요소 수 제한 없음 (픽셀 방식은 exam_1의 720색에서 색이 섞여 폐기). 여러 쪽에 걸친 요소는 쪽마다 따로 기록
- 구역은 겹칠 수 있음: 수식 ⊂ 문단, 글상자 안 문단 ⊂ 글상자
- **검증** (`test_metrics.hwpx`, 요소 7개): 모두 추출, XML 좌표와의 차이 최대 0.2mm (300 DPI에서 약 2px). 정답·예측을 같은 방식으로 렌더링하므로 평가에는 영향 없음

| 요소 | 색 넣는 위치 |
| --- | --- |
| 문단 | 글자 모양을 복제해 음영색만 (글자 칸이 면으로 칠해짐). 글자색·밑줄·취소선은 원래대로 → 밑줄 유무가 위치(M5)에 섞이지 않고, 확인용 그림에서 글자를 읽을 수 있음 (연한 색 팔레트) |
| 수식 | 수식 글자색 |
| 글상자·사각형·타원 | 테두리 색 + 안쪽 채우기 |
| 선 | 선 색 |
| 표·셀·그림 | 칸: borderFill을 복제해 배경 채우기 색 / 표: 칸 구역들을 감싸는 상자 / 그림: 같은 자리에 한 가지 색 PNG를 넣음 (2026-11-19, 한글 확인 전) |

### 4.2 지표

모든 지표는 **0~1, 클수록 좋음**으로 통일

| 지표 | 구성 요소 | 방향 |
| --- | --- | --- |
| M0 파일 유효성 | — | 0 / 1 |
| M1 텍스트 정확도 (1 − CER) | 내용 | ↑ |
| M2 수식 정확도 (1 − 수식 토큰 오류율) | 내용 | ↑ |
| M3 구조 정확도 | 계층 | ↑ |
| M4-a 스타일 일치 | 스타일 | ↑ |
| M4-b 스타일 공유 | 스타일 | ↑ |
| M5 위치 일치 | 배치 | ↑ |
| M6 편집 반응 일치도 | 배치 | ↑ |
| M7 비텍스트 일치 | 배치 | ↑ |

구역 하나 = 정답 요소 하나. 예측(시스템이 만든 HWPX)은 구역 안에 들어온 요소들로 채점합니다.

### 4.3 공통 규칙

- **방향 통일**: 오류율 기반 지표는 `1 − min(1, 오류율)`로 바꿈. 오류율은 삽입 때문에 1을 넘을 수 있으므로 0 아래로 내려가지 않게 자름. 선행 연구와 비교할 수 있도록 원래 오류율(CER 등)도 결과 파일에 함께 기록
- **환각 감점**
  - M1·M2: 구역 밖 예측 글자·수식 토큰 수를 오류에 더함
  - M3·M4-a·M4-b·M5·M7: 분모에 구역 밖 예측 요소(개체) 수를 더하고, 그 요소의 점수는 0으로 처리
- **최종 점수** = M0 × Mk (한글에서 열리지 않으면 모든 지표 0)
- **Overall Score**: 구성 요소(내용·계층·스타일·배치)별로 먼저 평균을 낸 뒤 네 값을 평균하고 M0를 곱함. 지표별 점수도 함께 공유
- **해당 없는 지표는 제외**: 문서에 수식이 없으면 M2, 비텍스트 개체가 없으면 M7을 0이나 1로 채우지 않고 평균에서 뺌 (구성 요소 안의 지표가 모두 해당 없으면 그 구성 요소도 제외)
- **M0 통과율**: M0의 문서 평균을 함께 보고 (TexOCR의 컴파일 성공률에 대응)

**Overall Score**

```latex
\text{Overall} = M_0 \times \frac{1}{4}\left( \underbrace{\frac{M_1 + M_2}{2}}_{\text{내용}} + \underbrace{M_3}_{\text{계층}} + \underbrace{\frac{M_{4a} + M_{4b}}{2}}_{\text{스타일}} + \underbrace{\frac{M_5 + M_6 + M_7}{3}}_{\text{배치}} \right)
```

**M0 파일 유효성**

```latex
M_0 = \begin{cases} 1 & \text{한글에서 오류 없이 열림} \\ 0 & \text{그 외} \end{cases} \qquad \text{최종 점수} = M_0 \times M_k
```

**M1 텍스트 정확도**

```latex
M_1 = 1 - \min\left(1,\ \frac{\sum_{\text{구역}} \text{편집 거리}(\text{정답 글자},\ \text{예측 글자}) + \text{구역 밖 예측 글자 수}}{\text{정답 전체 글자 수}}\right)
```

**M2 수식 정확도** (한글 VisualString 기준 토큰: 정답·예측을 한글로 열어 수식마다 VisualString을 읽고, 공백을 무시하고 토큰으로 나눠 비교. 선행 연구의 LaTeX 토큰과는 단위가 다름)

```latex
M_2 = 1 - \min\left(1,\ \frac{\sum_{\text{수식}} \text{편집 거리}(\text{정답 토큰},\ \text{예측 토큰}) + \text{구역 밖 예측 수식 토큰 수}}{\text{정답 전체 토큰 수}}\right)
```

**M3 구조 정확도** (종류: 문단·글상자·표·셀·수식·그림 / 소속: 담고 있는 그릇)

```latex
M_3 = \frac{\text{종류와 소속이 모두 같은 구역 수}}{\text{전체 구역 수} + \text{구역 밖 예측 요소 수}}
```

**M4-a 스타일 일치** (부분 강조는 글자 단위로 따로 계산)

```latex
M_{4a} = \frac{\text{모양 정의 내용이 같은 구역 수}}{\text{전체 구역 수} + \text{구역 밖 예측 요소 수}} \qquad M_{4a}^{\text{강조}} = \frac{2 \times \text{양쪽 모두 강조된 글자 수}}{\text{정답 강조 글자 수} + \text{예측 강조 글자 수}}
```

**M4-b 스타일 공유** (정의 묶음: 같은 정의 번호를 쓰는 구역의 집합. 정답·예측 묶음을 겹침이 최대가 되게 1:1로 짝지음)

```latex
M_{4b} = \frac{\text{짝지어진 정의 묶음에 함께 속한 구역 수}}{\text{전체 구역 수} + \text{구역 밖 예측 요소 수}}
```

**M5 위치 일치** (예측 위치: 구역 안 예측 요소들을 감싸는 상자. **선은 제외**하고 M7에서 평가)

```latex
M_5 = \frac{1}{\text{구역 수} + \text{구역 밖 예측 요소 수}} \sum_{\text{구역}} \frac{\text{정답·예측 위치가 겹친 넓이}}{\text{정답·예측 위치를 합친 넓이}} \qquad (\text{구역 수, 구역 밖 요소 수 모두 선 제외})
```

**M6 편집 반응 일치도**

```latex
M_6 = M_5(\text{문장 삽입한 정답},\ \text{문장 삽입한 예측})
```

**M6 편집**: 문장 삽입 (첫 본문 문단 끝에 문장 한 줄 추가). 다른 편집은 이후 하나씩 추가.

- **편집 방법: XML 편집** — 문장을 `<hp:t>`에 넣고 그 문단의 `linesegarray`를 비운 뒤, 한글로 열어 PDF로 내보내 렌더링. 한글 자동화로 직접 타이핑할 필요 없음
- **편집 대상** (2026-11-19): 정답은 평가 쪽에 보이는 본문(그릇 밖) 문단 중 첫 번째 (없으면 보이는 첫 문단, 예: 모든 글이 표 안에 있는 이력서), 예측은 그 정답 구역에 배정된 예측 문단 (없으면 M6 = 0). 작은 칸이 대상이 돼 표가 다음 쪽으로 밀리는 극단적인 편집이 돼도 첫 문단 규칙을 유지 (2026-11-19 확정, 가장 넓은 문단 안은 채택하지 않음). 문장으로 밀린 내용도 보이게 정답은 평가 쪽 + 다음 쪽까지 렌더링

**M7 비텍스트 일치** (대상: 그림·표·그래프·도형(선 포함) / 종류 일치: 같으면 1, 다르면 0)

```latex
M_7 = \frac{1}{\text{정답 개체 수} + \text{구역 밖 예측 개체 수}} \sum_{\text{정답 개체}} \text{종류 일치} \times \frac{\text{겹친 넓이}}{\text{합친 넓이}} \times \text{내용 유사도}
```

**M7 내용 유사도**

| 개체 | 비교 방법 |
| --- | --- |
| 그림 | SSIM (정답 크기로 맞춘 뒤 비교) |
| 표 | TEDS (행·열·병합 + 셀 글자) |
| 그래프 | SSIM (이미지로 삽입) |
| 선 | 1 − min(1, 선 거리 / τ), 선 거리 = (시작점 거리 + 끝점 거리) / 2, τ = 허용 거리 |

- 선은 넓이가 거의 0이라 IoU 대신 내용 유사도(양끝점 거리)만으로 위치를 평가 (선의 IoU 항은 1로 둠)

```latex
TEDS = 1 - \frac{\text{TreeEditDistance}(\text{예측 표},\ \text{정답 표})}{\max(|\text{예측 표}|,\ |\text{정답 표}|)}
```

### 4.4 평가 도구 구현 현황

| 단계 | 파일 | 상태 |
| --- | --- | --- |
| 정답 렌더링 + 입력 PDF | `render_gt.py`, `data/split.json` | 완료 |
| HWPX → 평가 요소 | `hwpx_parse.py` | 완료 |
| 요소별 색칠 | `colorize.py` | 완료 (표 칸·그림 2026-11-19 추가, 한글 확인 전) |
| HWPX → PDF → PNG | `render.py` | 완료 |
| 색 → 구역 | `zones.py` | 완료 (PDF 색 값 방식, `zonemap.py`로 색칠·PDF·구역을 명령 하나로, exam_1에서 확인) |
| 수식 VisualString 추출 | `equations.py`, `render.py` | 완료 (exam_1 522개, exam_10 444개, 빈 값 0) |
| 구역 ↔ 예측 짝짓기, 구역 밖 판정 | `match.py` | 완료 (테스트 문서로 확인) |
| 지표 계산 (M0·M1·M5 → M3·M4 → M7 → M2 → M6) | `metrics/` | M0~M7 구현 (`metrics.py`, `objsim.py`, `m6.py`). M0·M1·M2·M3·M4·M5·M7은 변형 문서에서 예상값과 일치, 표·그림 M7과 M6은 한글 확인 전 |
| 실행·결과 저장 | `run_eval.py` | 구현 (한글 확인 전). `--pred GT`로 정답 vs 정답 자기 확인 |

- 테스트: 정답 vs 정답 = 모든 지표 1.0, 깨진 파일 = M0 0, 변형 문서 1개(`test_metrics.hwpx` 기반)로 각 지표가 의도대로 깎이는지 확인
- 변형 문서 `test_metrics_pred.hwpx` (2026-11-17, 사용자 작성): 제목 그대로, 본문 A 3글자 변경, 본문 B 밑줄 해제, 수식 `y+1` → `y+2`, 글상자 → 일반 문단, 선 31.6mm 이동, 새 글상자 추가. 짝짓기 결과는 모두 의도대로 (새 글상자와 그 안 문단 = 구역 밖 2개)
- 색칠 전후 배치 확인: `check_layout.py` (원본 PDF와 색칠본 PDF의 글자 위치 비교)
- 참고: 한글은 저장할 때 글자 모양 번호를 다시 매김 (변형 문서에서 제목의 charPr 9 → 8) → M4는 번호가 아니라 정의 내용으로 비교

## 5. 미정

- [x] M6 실현 가능성: XML 편집 후 linesegarray 삭제 시 한글이 줄을 다시 계산하는지 → **다시 계산함** (빈 태그 또는 삭제 모두. 빈 문단 하나만 있어도 뒤 문단까지 재계산. 모든 문단에 옛날 값이 있으면 재계산하지 않음)
- [ ] 그래프: 이미지로 시작, 한글 차트 개체로 구현 가능한지 확인 후 결정
- [ ] 밀림 대응: 실험에서 구역 매칭이 밀리는 사례가 나오면 내용 기반 짝짓기 추가 검토 (판단 기준 후보: 구역별 CER과 페이지 전체 CER(순서 무관)의 차이)
- [x] 선 허용 거리 τ 값 (mm 단위로 고정) → 5mm로 확정 (2026-11-19, `--tau`로 바꿀 수 있음)
- [ ] 사각형·타원의 M7 내용 유사도 (현재는 종류·IoU로만 평가)
- [ ] 구역 밖 판정 기준: 겹친 넓이 0인지, 일정 비율 미만인지
- [ ] 팀원용 실험 전략 가이드: 프롬프트 전략(ReAct, CoT, ToT 등), 도구 추가 방향
- [x] 한컴 렌더링 환경: 한/글 자동화 기능 등 공식 개발자 도구 확인. 안 되면 오픈소스 HWPX 편집기 검토 (단, 최종 평가와 M0는 한글 기준)
  → **한글 자동화로 확정**: PrintToPDF로 PDF 저장 후 PyMuPDF로 PNG (수동 PDF 내보내기 결과와 같음을 확인)
- [ ] XML 변환 도구 공유 시 오류 메시지 형식: 에이전트가 읽고 고칠 수 있도록 위치와 원인을 명시
- [x] 색칠 전후 배치 동일 확인: 원본과 색칠본의 글자 위치 비교 → 같음 (`check_layout.py`, 허용 0.1mm = 300 DPI 약 1픽셀). exam_1 16·17쪽 612글자 차이 0mm, test_metrics 최대 0.0975mm (본문 글자가 고르게 아주 조금 밀림, 원인 미상)
- [x] 표·셀·그림 색칠 방법 → 칸 배경색, 표 = 칸 구역 합, 그림 = 한 가지 색 PNG로 교체 (2026-11-19 구현, 한글에서 열리는지 확인 필요)
- [x] 겹친 구역(수식 ⊂ 문단 등)에서 예측 요소를 어느 구역에 배정할지 (가장 안쪽 구역 우선 등)
- [ ] 선 짝짓기: 지금은 IoU로만 짝지어 선이 많이 움직이면 빠진 선 + 구역 밖 선으로 두 번 감점될 수 있음. 실제 문서에서 문제가 생기면 끝점 거리 짝짓기로 보완
- [x] 표·그림 캡션 평가 → `hwpx_parse.py`가 개체 안 `hp:caption` 문단을 그 개체의 자식 문단 요소로 읽도록 수정 (2026-11-23). 캡션 번호(`hp:autoNum`)는 보이는 번호 글자로 읽음. 51개 정답 문서에는 캡션이 없어 예측 쪽에만 영향
- [x] 고정폭 빈칸 평가 → `hp:fwSpace`를 빈칸 한 칸으로 읽도록 수정 (2026-11-23). 정답 12개 문서에 있음 (exam_4 719개 등)

## 6. 알려진 한계 (추후 해결)

- PDF에서 구분할 수 없는 작성 방식(예: 테두리 없는 표 안의 이미지 vs 위치로 맞춘 이미지)은 현재 M3·M7에서 다르게 판정됨. 평가 전 정규화 규칙(보이지 않는 그릇 풀기, 태그 → 공통 레이아웃 대응)으로 보완 예정

## 7. 수정 기록

- **2026-11-02**
  - 최초 작성
- **2026-11-07**
  - 선을 M5에서 제외하고 M7에서 양끝점 거리로 평가 (중간발표 기준)
  - M7 이름을 "비텍스트 일치"로 변경 (중간발표 기준)
  - 정답 구역 생성 방식에 Design2Code 근거 명시
  - 환각 감점을 M1~M7에 추가
  - 모든 지표를 0~1, 클수록 좋음으로 통일
  - 밀림 대응을 확정 규칙에서 미정으로 이동
  - 데이터셋 분할 확정: 개발용 10개(문서 유형별 2개) / 평가용 40개
  - 실행과 평가의 분리 확정: 실행 입력은 PDF만, 평가 지표는 피드백으로 쓰지 않음
  - Overall Score 확정: 구성 요소별 평균 후 평균 × M0, 해당 없는 지표 제외, M0 통과율 보고
  - 미정에 실험 전략 가이드, 한컴 렌더링 환경, 변환 도구 오류 메시지 형식 추가
  - M6 편집 방법 확정: XML 편집 + 해당 문단 linesegarray 비우기 (줄 배치 재계산 실험 결과)
  - 매핑 도구는 줄 배치(linesegarray)를 계산하지 않고 한글에 맡기기로 확정
  - 기준 렌더링 환경 기록: Windows, 한글 2024 (13.0.0.645, 본인 연구실 PC)
  - 렌더링 DPI 300으로 고정 (0.12mm 선이 150 DPI에서는 1px 미만이라 뭉개짐)
- **2026-11-09**
  - 데이터셋 방식 변경: 정답은 원본 문서 전체, 입력은 평가 쪽만 잘라낸 PDF, 평가는 평가 쪽만 (문서당 2쪽 → 1~2쪽)
  - 파일 이름 규칙 확정: `{유형}_{번호}` (0~9)
  - 개발용 확정: 각 유형의 `_0`, `_5`
  - M2 정규화 방식 변경: LaTeX 변환 → 한글 VisualString(한글이 만든 고정 정규형) 기준 토큰 비교
  - 정답 렌더링 방법 확정: 한글 자동화 PrintToPDF → PyMuPDF 300 DPI PNG (미정 해결)
  - 정답 렌더링·입력 PDF 생성 (`render_gt.py`, `split.json`)
  - 정답 구역 생성 구현·검증: 평가 요소 정의, 색칠 규칙(문단은 음영색으로 면 칠하기), 구역 추출 (오차 최대 0.2mm)
  - 4.4 평가 도구 구현 현황 추가. 미정에 색칠 전후 배치 확인, 표·그림 색칠, 겹친 구역 배정 추가
- **2026-11-10**
  - 개발용 시험지 변경: `exam_0` → `exam_1` (`exam_0`에 수식 개체가 없어 M2 개발 불가). `exam_0`은 평가용으로 이동
  - 수식 VisualString 추출과 M2 계산 구현 (`equations.py`, `render.py`가 렌더링할 때 `equations.json`도 저장)
  - `exam_10` 추가 (평가용, 1~2쪽, 수식 444개): 시험지 중 수식 개체가 있는 문서가 `exam_1`뿐이라 평가용 수식 문서 보강. 전체 51개, 평가용 41개
  - 수식 토큰 명령어 목록을 공식 문서(수식 rev 1.3) 기준으로 교체 + 한글 출력에서 확인한 CDOT·SMALLINTER, `!=` = `neq` 통일
  - 구역 짝짓기 구현 (`match.py`): IoU 최대 구역 배정, 구역 밖 판정 (미정 ‘겹친 구역 배정’ 해결)
  - 구역 추출 방식 변경: 픽셀 색 판정 → PDF 벡터 색 값 정확 비교 (exam_1은 요소 720개라 픽셀 방식에서 색이 섞임). 칠하지 않는 부분과 색이 겹치지 않게 원본 문서에 쓰인 색은 팔레트에서 제외
- **2026-11-11**
  - `zonemap.py` 추가: 색칠 → 한글 PDF 한 번 → PDF 색 값으로 구역 (exam_1 몇 초). `render.py --pages`로 평가 쪽만 PNG
  - `render.py`: PDF가 다 써진 뒤 문서를 닫도록 수정 (바로 닫으면 큰 문서에서 0바이트 PDF, 숨은 한글이 남아 이후 실행도 실패 → `taskkill /f /im Hwp.exe`)
  - `equations.py`에 `vocab`(저장된 정답 수식의 토큰 집계), `probe`(한글에서 수식을 만들어 VisualString 확인) 추가
  - 다음 할 일: 변형 문서 1개(코드로 생성) → M0·M1·M5 → M3·M4 → M2 연결 → 표·그림 색칠 후 M7 → M6
- **2026-11-17**
  - 변형 문서(`test_metrics_pred.hwpx`)로 구역·짝짓기 확인
  - 짝짓기에 ‘그릇 안으로 다시 배정’ 규칙 추가 (글상자를 문단으로 만든 경우 M1이 두 번 깎이던 문제)
  - 문단 색칠을 음영색만으로 변경 (밑줄 때문에 위치 점수 0.98이 나오던 문제 해결 → 1.00), 팔레트를 연한 색으로
  - `match.py` 출력에 정답 `g:`, 예측 `p:` 표시 (번호가 문서마다 따로 매겨짐)
  - 색칠 전후 배치 동일 확인 완료 (미정 해결), 선 짝짓기는 실제 문서에서 문제가 생기면 보완하기로 함 (미정 추가)
- **2026-11-18**
  - `metrics.py`: M0·M1·M3·M4-a(+강조)·M4-b·M5 구현. 정답 vs 정답 모두 1.0, 변형 문서 M1 0.878 · M3 0.556 · M4-a 0.8(강조 0.857) · M4-b 0.8 · M5 0.5로 미리 계산한 값과 일치, 깨진 파일 M0 0
  - M4는 문단 구역만 대상 (분모 = 정답 문단 구역 + 구역 밖 예측 문단). 정의는 내용으로 비교하고 xxxIDRef 속성은 빼고, 강조 = 굵게·기울임·밑줄·취소선
  - 시행착오·테스트 기록 문서 `실험 기록.md` 추가
- **2026-11-19**
  - M2를 짝짓기에 연결 (변형 문서 0.889). 수식이 아닌 정답 구역에 배정된 예측 수식의 토큰도 오류로 더함
  - 표 칸·그림 색칠과 표 구역, 선 끝점 기록 추가
  - M7 구현 (`objsim.py`: 표 TEDS, 그림 SSIM, 선 끝점 거리). 사각형·타원·글상자는 내용 유사도 1, τ 임시 5mm
  - M6 구현 (`m6.py`), 편집 대상 규칙 확정
  - `run_eval.py`: 문서별 M0~M7 + Overall, 정답 구역은 data/gt/{문서}/zones에 한 번만 만듦, `--pred GT` 자기 확인
  - 자기 확인(정답 vs 정답) exam_1·resume_0·report_0 모두 모든 지표 1.000 (3차 실행, 시행착오는 `실험 기록.md`)
  - 확정: 선 허용 거리 τ = 5mm, M6 편집 대상은 첫 문단 규칙 유지
  - 짝짓기: IoU가 같으면 종류가 같은 구역 우선 (칸 하나짜리 표), M3 소속 비교를 바로 위 그릇 종류 + 구역이 있는 가장 가까운 조상 기준으로 수정, 한글 PDF 멈춤 시 자동 재시작·재시도
  - 개발용 10개 자기 확인: 모두 해당되는 지표 1.0, M0 통과율 1.00 (385초)
  - PDF 만드는 방식을 인쇄(PrintToPDF) → 다른 이름으로 저장(SaveAs PDF)으로 변경. test_metrics·exam_1·report_0에서 구역(차이 최대 1px)과 글자 위치(차이 0mm)가 같음을 확인, ‘인쇄 중입니다’ 창이 뜨지 않음. 인쇄 방식은 코드에서 삭제
- **2026-11-22**
  - 중간 산출물의 수식 형식을 LaTeX → 한글 수식 스크립트로 변경 (평가 M2와 같은 문법, LaTeX→한글 변환기 불필요). 스키마 `equation` 블록의 `latex` → `script`, 글자 조각의 `equation` 설명 변경
  - 스키마 v0.2 설계 방향 결정: 한글 저장 구조와 같은 트리, 스타일 먼저 정의 후 참조(칸 모양·선 채우기 모양 추가), 공간 정보를 적용 값/참고 값으로 구분
  - 표 XML 규칙 실험 (`hwpx xml rule.md` 3.11). 평가 코드가 캡션을 빠뜨리는 문제를 미정에 추가
  - 협업 기반 정리 (2026-11-19~22): GitHub 비공개 저장소 첫 업로드(평가 도구·XML 도구·문서·자기 확인 결과, 정답 데이터·DLL은 Google Drive), `agents/{이름}/` 작업 폴더, 개발·커밋·실험 기록 규칙 `AGENTS.md`(Codex·Claude Code 공용), 노션 실험 결과 데이터베이스
- **2026-11-23**
  - 표·그림·머리말·꼬리말·각주·글머리표·타원·글자 모양·탭·단 구분선·누름틀 XML 규칙 실험 (`hwpx xml rule.md` 3.11~3.16, 4.6)
  - 개발용 정답 XML 요소 집계 도구 `tools/xml_inventory.py` 추가, 결과 `docs/xml_inventory_dev.md`
  - 미정에 고정폭 빈칸 평가 문제 추가, 그림 캡션도 캡션 문제에 포함
  - 평가 코드 수정 (`hwpx_parse.py`): 캡션 문단을 요소로 읽기, 고정폭 빈칸 = 빈칸, 자동 번호(캡션·각주) = 보이는 번호 글자 (쪽 번호 제외). 자기 확인 다시 필요
- **2026-11-25**
  - 스키마 v0.2 초안 (`mapping/schema/ir_v0.2.schema.json`): 한글 저장 구조와 같은 트리, 스타일 먼저 정의, 관측값 `obs`(PDF에서 읽은 위치·글꼴·선·면, XML에는 넣지 않음), 이름 있는 문단 스타일
  - 매핑 도구 1차 (`mapping/ir2hwpx.py`): 빈 문서 템플릿 위에 스키마의 모든 요소 변환, 오류는 JSON 경로와 함께 출력. 한글에서 열림 확인
  - 평가 철학 점검 후 결정: **M4-a는 엄격하게 유지** (화면에 안 보이는 속성까지 정의 전체 비교, 범위를 보이는 속성으로 좁히지 않음). 매핑 도구는 같은 내용의 정의를 합치지 않음(중복 정의는 M4-b 감점으로 둠). 자기 피드백 도구는 나중에, 수식 크기·탭 폭 대략값은 한글 확인 후 판단, 수식 PUA 해석은 추출 단계에서 문제가 생기면, 고정 배치 남용은 실험하며 확인. 영문 글꼴 따로 지정(`fontLatin`)은 미정
  - 에이전트 하네스로 **pi** (`@earendil-works/pi-coding-agent`, WSL) 사용 결정. 순서: ① 도구 없이 LLM만 (pi 기본 read/write/edit, 쪽 이미지 → JSON) ② 이후 커스텀 도구(PDF 추출·검사 등)를 pi 확장으로 추가. 모델은 Claude 또는 OpenRouter
  - 실행 환경 `agents/hslee/` (`run.py`): 문서마다 격리 작업 폴더(입력 PDF·쪽 PNG·스키마만), pi는 저장소 AGENTS.md·CLAUDE.md를 읽지 않음(`-nc`), bash 없음. 그림은 LLM이 `crop:p{쪽}:{x},{y},{w},{h}`(mm)로 영역만 쓰고 러너가 PDF에서 잘라 넣음. 실험 이름 `hslee_llmonly_{월일}`
  - 에이전트 격리 방식: 작업 폴더를 저장소 밖(`~/.cache/pdf2hwpx_runs/`)에 두고, pi 확장 `sandbox_guard.ts`로 작업 폴더 밖 경로·허용 외 도구를 차단, pi에 넘기는 환경 변수 최소화, 프롬프트에 평가 지표를 쓰지 않음. bash를 여는 도구 단계에서는 bubblewrap 등 OS 격리 추가
- **2026-11-27**
  - 짝짓기를 IoU 기반 → 글자 우선(문단·수식은 문서 순서 글자 맞대기, 개체·그릇은 안 글자 따라가기·칸 주소·같은 종류 거리)으로 변경 (4.1). 지표 공식은 그대로, 위치만으로 짝짓는 대체 규칙은 두지 않음
- **2026-11-28**
  - 에이전트 실행을 pi CLI subprocess → pi SDK 하네스(`agents/hslee/harness/agent.ts`, pi 1.6.0 고정)로 교체. 모델·도구·가드·시스템 프롬프트·세션·이벤트 기록을 코드로 구성하고, `run.py`는 실험 진입점(준비·하네스 호출·그림 잘라내기·변환·기록)으로 유지. 문서마다 하네스 프로세스 하나. LLM에 주는 기능(read·write·edit, 프롬프트, 가드)은 같음
  - 고정 단계(준비·그림 잘라내기·변환)를 `run.py`에서 하네스로 옮김 (`agents/hslee/pipeline.py`를 하네스가 LLM 실행 앞뒤에 고정 순서로 부름, LLM 도구 아님). 각 단계를 세션에 `[pipeline:*]` 메시지로 남겨 `trajectory.html`에서 함께 봄. `[pipeline:prepare]`는 LLM 입력에도 들어감 (LLM only 실험 이후 변경, 그 결과와 조건이 조금 다름). `run.py`는 문서 목록·설정·기록만
  - 에이전트 입력에 쪽 정보 JSON(`page_k.json`) 추가: PDF에서 그대로 읽은 글자 조각(글꼴·크기·색·flags·bbox·기준선), 선·면, 그림 위치, 글꼴 목록만 (계산·추정값 없음, mm 단위). 기본 프롬프트를 `prompts/base.md`로 바꾸고 `llm_only.md`는 재현용으로 남김
  - 모델용 도구를 FastMCP 서버(`agents/hslee/mcp/server.py`, fastmcp 4.2.6)로 추가하고 첫 도구로 `check_ir`(최종 변환과 같은 코드로 임시 폴더에서 변환해 보고 오류 반환) 구현. 고정 단계는 계속 하네스가, 모델이 필요할 때 부르는 도구만 MCP로. `run.py --toolset files|check`(기본 check)로 비교. 같은 도구 오류 10번 연속이면 중단
- **2026-11-30**
  - 왕복 검증 도구(`mapping/hwpx2ir.py`, `roundtrip.py`) 추가. dev 오프라인 비교에서 M4-a 0의 원인은 매핑 도구가 빈 문서에서 복사하는 고정값(`textDir`, `shadow@color` 등)과 스키마에 없는 속성으로 확인 (고치지 않고 원인 파악까지만)
  - 스키마 v0.3 (`mapping/schema/ir_v0.3.schema.json`): PDF에서 그대로 얻을 수 있는데 스키마에 없던 것만 추가. 수식 `width`·`height`·`baseline`, 글자 `fonts`(언어별 글꼴), 다각형(`kind: polygon` + `points`, 글상자도), 타원 글상자, 둥근 모서리 `round`, 선 끝 모양(`head`·`tail`·크기·`cap`), `startNumbers`(쪽·각주·미주 시작 번호). 모두 선택 항목이라 0.2 문서도 통과. PDF로 정확히 알 수 없는 것(묶음 개체 구조, 혼합 기준 배치, 문서 단위 기본값 등)은 넣지 않음
  - 매핑 도구: 위 항목 반영, 수식 기준선 기본값 66 → 85 (dev 정답 다수), 채우기 없는 글상자를 투명으로 (흰색 불투명이 뒤의 선·글자를 가리던 문제). 역변환: 선·다각형 배율(orgSz→화면 크기) 반영, 묶음 개체는 안쪽 도형을 풀어서 옮김
  - 에이전트: 작업 폴더 스키마·예시를 v0.3으로, `page_k.json` 선에 `cap` 추가, 프롬프트에 v0.3 항목을 쪽 정보로 채우는 법
  - 왕복 검증은 여기서 멈춤: 스키마로 표현할 수 있는 정보에 한계가 있음을 확인 (v0.3 후에도 M5 평균 0.19, 위치 근사·평가 코드가 다각형·묶음 개체를 다루지 않음)
  - 정답 없이 얻는 피드백: 1단계로 렌더링 없는 `compare_pdf` (ir.json ↔ 입력 PDF 값 직접 비교, MCP 도구, `--toolset compare`). 2단계로 Windows 한글 렌더링을 WSL에서 불러 입력 PDF와 비교하는 도구 (예정). LibreOffice·자체 렌더러는 한글과 배치가 달라 잘못된 신호 위험이 있어 보류
  - 정답 없는 피드백 2단계: `render_pdf` (MCP, `--toolset render`). WSL에서 Windows conda 파이썬을 불러 평가와 같은 한글 렌더링(`eval/render.py` 사본)으로 PDF를 만들고 입력 PDF와 글자 위치·쪽 수를 비교, 겹쳐 그린 그림을 모델이 봄. `compare_pdf`와 따로 두어 비교 실험. 개발은 실험 중인 폴더와 분리한 worktree(`~/PDF_to_HWPX_render`, 브랜치 `hslee/render`)에서
  - `render_pdf` 한글 실행 방식: 렌더링마다 한글을 켜고 끄면 창이 잠깐 만들어지며 포커스를 가져가 전체 화면 프로그램이 내려감 → Windows 쪽 담당 프로세스(`render_daemon.py`)가 한글을 한 번만 숨김 상태로 켜 두고 요청 파일을 차례로 처리, 30분 동안 요청이 없으면 종료. 평가 코드의 `restart()`처럼 모든 `Hwp.exe`를 강제 종료하는 동작은 쓰지 않음 (사용자 문서·평가 한글 보호)
- **2026-12-01**
  - 문서 병렬 처리: `run.py --jobs N` (기본 1). 문서마다 하네스 하나를 스레드 풀로 동시 실행, 진행 줄에 `[문서]`, 문서가 끝날 때마다 `agent_log.json` 갱신(`jobs`, `wall_seconds`), Ctrl+C·SIGTERM이면 하네스와 그 자손(MCP 서버는 다른 프로세스 그룹이라 부모 관계로 찾음)을 모두 끔. 처음 묶음은 `--stagger`초 간격으로 시작. 문서 하나에 15~25분 걸려 dev 10개 순차 실행이 3~4시간이었음

  - 규칙 초안 (`agents/hslee/draft.py`, `run.py --draft --prompt draft`): PDF에서 잴 수 있는 것(쪽·여백, 2단, 문단 나누기·문단 모양, 글자 모양·자간, 표 격자·병합·테두리·안쪽 여백, 그림 `crop:`, 선·사각형, 머리말·쪽 번호, 수식 자리 크기·기준선)은 코드가 `ir.json` 초안으로 채우고, LLM은 수식 스크립트·Type3 글꼴·띄어쓰기·스타일 이름·각주 등 규칙이 못 하는 것만 `edit`로 고침. 근거: `hslee_nemotron_1201`에서 글자 양은 맞는데(84~102%) 구조·배치가 틀렸고, 정답 왕복 상한도 0.67이라 모델보다 구조·배치 쪽 손실이 큼. 간격은 한글 줄 배치 규칙(rule 3.6·3.11·3.17)에 맞춰 PDF 기준선이 같은 자리에 오도록 계산, 줄 간격은 고정값(pt)
  - `page_k.json`을 줄·선·그림 하나가 한 줄인 형태로 (한 줄짜리 100KB JSON을 `read`가 못 읽어 모델이 `edit`로 줄을 나누려다 실패를 반복함)
- **2026-12-02**
  - 에이전트 모델을 학교 GPU 서버에 직접 띄운 Qwen3.8-27B(vLLM)로 (무료 API는 일일 한도·429로 문서 대부분이 멈춤). 서버 접속 제약(code-server 프록시, 요청 1MB, 이미지 8장)은 하네스에서 맞춤 (`--page-px`, `--max-request-kb`)
  - test 41개 실행 조건: 같은 설정의 dev Overall이 초안만(0.402)보다 높을 때. `hslee_draft_qwen38_v2_1202` 0.435로 실행했으나 Windows 업데이트 재시작으로 평가 전 중단 → 다시 실행 예정
