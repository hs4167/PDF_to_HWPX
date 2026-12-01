# PDF_to_HWPX (`egus05`) 실험 방법 및 결과 정리

- 기준 환경: Windows, 한글 2024 (`13.0.0.645`), `eval/run_eval.py`
- 주력 모델: `gemini-4-hydrogen` (`MEDIUM` / `LOW` 비교 후 `LOW`로 통일)
- 결과 렌더링 PDF 모음: `total_img/`

---

## 1. A안: LLM 직접 OWPML XML 생성 방식

관련 파일: `agents/egus05/prompts.py`, `agents/egus05/hwpx_packager.py`

LLM이 PDF를 보고 `section0.xml`을 직접 생성한 뒤 기본 `header.xml`과 함께 HWPX ZIP 규격으로 패키징하는 방식입니다.

### 1) `direct` (단순 프롬프트 Baseline)
- **방법**: OCR·CoT·세부 OWPML 문법 없이 PDF 페이지 이미지, 기본 템플릿 요약, 스타일 주입 요약, 쪽 수만 전달해 XML을 생성합니다.
- **특징**: 모델이 자유롭게 문단·표를 배치해 사람 눈에는 인상이 자연스럽지만, 위치/구역 오차로 IoU 짝짓기가 끊어지면 `M1=0.000`으로 깎입니다.
- **결과 (5문서)**:
  - `egus05_h_direct_1122` (`MEDIUM`): `M0=1.00`, Overall **0.1523** (`exam_1` 0.063, `paper_0` 0.227, `legal_0` 0.186, `resume_0` 0.207, `report_0` 0.079)
  - `egus05_h_direct_low_1125` (`LOW`): `M0=1.00`, Overall **0.1241** (`exam_1` 0.016, `paper_0` 0.181, `legal_0` 0.143, `resume_0` 0.238, `report_0` 0.043)

### 2) `cot_ocr_rules` (Structured CoT + 규칙 + OCR)
- **방법**: 4단계 CoT(`골격 → 스타일 사전 → 계층/배치 → 체크리스트`), `CORE_HWPX_RULES`(OWPML 문법), PyMuPDF 추출 텍스트·좌표를 함께 제공합니다.
- **결과 (5문서)**:
  - `egus05_h_cot_1122` (`MEDIUM`): `M0=1.00`, Overall **0.2538** (`exam_1` 0.074, `paper_0` 0.455, `legal_0` 0.302, `resume_0` 0.299, `report_0` 0.139)
  - `egus05_h_cot_low_1125` (`LOW`): `M0=0.80`, Overall **0.1473** (`exam_1` 0.104, `paper_0` 0.307, `legal_0` 0.000 [`M0=0`], `resume_0` 0.228, `report_0` 0.097)

### 3) A안 + ReAct 시각 피드백 (`h_react`)
- **방법**: 1차 생성본을 한글 2024로 렌더링한 뒤 원본 PDF와 비교한 **SSIM·평균 세로 오차(`|dy|`)·쪽 수**를 보고 XML을 1라운드 수정합니다.
- **결과 (5문서)**:
  - `egus05_h_react_1124` (`MEDIUM`): `M0=0.80`, Overall **0.2955** (`exam_1` 0.211, `paper_0` 0.599, `legal_0` 0.643, `resume_0` 0.000 [`M0=0`])
  - `egus05_h_react_low_1125` (`LOW`): `M0=1.00`, Overall **0.2416** (`exam_1` 0.059, `paper_0` 0.340, `legal_0` 0.194, `resume_0` **0.489**, `report_0` 0.127)

---

## 2. B안: 중간 JSON + 결정론적 OWPML 매핑 방식

관련 파일: `agents/egus05/prompts_json.py`, `agents/egus05/json_to_hwpx.py`

LLM에게 복잡한 XML 태그·속성 생성을 맡기지 않고 **내용·계층·스타일·배치 JSON(v0.1)** 만 출력하게 한 뒤, Python(`json_to_hwpx.py`)이 `header.xml`·`section0.xml`·ZIP을 결정론적으로 조립합니다.
- **무료 로컬 OCR 결합**: Upstage API 크레딧 소진(`403`) 이후 `RapidOCR + pymupdf4llm + PyMuPDF find_tables` 조합으로 OCR 비용 \$0을 달성했습니다.

### 4) B안 기본 + ReAct (`egus05_b_json_1124`)
- **결과 (3문서, `LOW`)**: `M0=1.00`, Overall **0.4026** (`exam_1` 0.285, `resume_0` **0.619**, `report_0` 0.304, `NoM4a=0.4783`)
- **의의**: `LOW` 모델에서도 XML 문법 오류 없이 **`M0=1.00`** 을 안정적으로 보장하며, `direct`(`LOW` 0.1241) 대비 하네스 효과가 가장 뚜렷하게 나타났습니다.

---

## 3. Phase 1–4 확장 파이프라인 (`v4` 계열)

관련 파일: `agents/egus05/pdf_geometry.py`, `agents/egus05/equation_engine.py`, `agents/egus05/self_feedback.py`

B안에 정밀 벡터 기하 추출, 수식 엔진, 2-Pass 구조화, SSIM Hill-Climbing 안전장치를 결합한 파이프라인입니다.

### 5) `v4_best` (`--no-patch-react`, 전체 JSON 수정형 ReAct)
- **방법**: ReAct 라운드에서 패치 대신 JSON 전체를 재작성하고, SSIM/`|dy|`가 개선될 때만 반영합니다.
- **결과 (`egus05_v4_best_low_1125`, `LOW`, 3문서)**: `M0=1.00`, Overall **0.3253** (`exam_1` 0.140 [`M1=0.367`], `resume_0` 0.466, `report_0` **0.370** [`M3=0.660`, `M5=0.439`, `M6=0.460`, `M7=0.254`])

### 6) `v4_examfix` (자동 쪽 나눔 보정)
- **방법**: 다중 페이지 문서에서 `bbox.page`가 바뀔 때 `json_to_hwpx.py`가 자동으로 `pageBreak="1"`을 삽입해 1·2쪽 겹침을 방지합니다.
- **결과 (`egus05_v4_examfix_1124`, `MEDIUM`, `exam_1`)**: `M0=1.00`, Overall **0.1452** (평균 `|dy|` `15.63 → 5.26mm`, 시각적 배치 크게 개선)

### 7) `v4_full` (`--two-pass` + 패치형 ReAct)
- **방법**: Pass 1에서 다단·영역 골격을 확정한 뒤 Pass 2에서 정밀 JSON을 생성하고, ReAct에서는 변경할 블록만 패치(`apply_json_patch`)합니다.
- **결과 (3문서)**:
  - `egus05_v4_full` (`MEDIUM`): `M0=1.00`, Overall **0.2961** (`M7` `0.161 → 0.338`, `resume_0 M7=0.443`)
  - `egus05_v4_full_low_1125` (`LOW`): `M0=1.00`, Overall **0.2991** (`exam_1` 0.109, `resume_0` 0.446 [`M7=0.408`], `report_0` 0.342) — `MEDIUM`과 `LOW` 성능이 동일 수준으로 유지됨

---

## 4. 한글 2024 실측 OWPML 규칙(`docs/실험 기록.md`) 반영

### 8) 단위·표 배치 보정 (`$0` 재빌드)
- **`egus05_b_json_rulefix_1125`**: `paraPr` `case=1x / default=2x` HWPUNIT, `flow` 표 `treatAsChar="0"`, `fixed` 표 `PAGE/PAGE` 적용 → Overall **0.209** (`exam_1` 0.299 [`M1=0.920`], `resume_0` 0.116, `report_0` 0.212). `fixed` 표의 `PAGE` 기준 변경으로 PyMuPDF 좌표(`PAPER` 기준)와 어긋나 `resume_0` 하락.
- **`egus05_b_json_casefix_1125`**: `fixed` 표 기준만 `PAPER/PAPER`로 복구 → `M0=1.00`, Overall **0.3906** (`exam_1` **0.299** [`M1=0.920`], `resume_0` **0.619**, `report_0` 0.254).

### 9) 확장 OWPML 스키마 반영 (`egus05_b_json_rules_1125`)
- **방법**: 위/아래첨자(`<hh:supscript/>`/`<hh:subscript/>`), 밑줄 모양(`underlineShape`), `DISTRIBUTE`/`FIXED` 줄간격, `header`/`footer`/`pageNum` 컨트롤, 다단 구분선(`colLine`) 추가.
- **결과 (`LOW`, 2문서)**: `M0=1.00`, Overall **0.2253**
  - `report_0`: **0.355** (`M3=0.703`, `M4b=0.500`, `M5=0.437`, `M7=0.293`)
  - `exam_1`: **0.095** (`colLine`·`pageNumber`는 정상 생성됐으나, `LOW`가 `textbox` 대신 일반 문단/`table`을 선택해 세로가 `3~13mm` 밀리며 IoU 매칭 실패)

---

## 5. 시각적 좌표 그리드 + JSON 골격 틀 (`--grid-frame`) 및 민감도 보정

관련 파일: `agents/egus05/grid_frame.py`, `agents/egus05/self_feedback.py`

`LOW` 모델이 내용(텍스트·수식)은 읽으면서도 `textbox`/`table` 선택이나 세로 위치(`y`)가 밀려 IoU 매칭이 끊어지는 문제를 줄이기 위해 도입했습니다.

### 10) `--grid-frame` 1차 (`egus05_b_grid_low_1125`)
- **방법**:
  1. 페이지 이미지 위에 **10/20mm 파란색 좌표 눈금선**과 `pdf_geometry` 실측 라벨(`[BOX_i]`, `[TBL_i]`, `[LINE_i]`, `[FIG_i]`)을 오버레이해 전달
  2. `pdf_geometry` 실측 `bbox`가 채워진 **JSON 골격 틀(Skeleton Frame)**을 함께 제공해 슬롯 채우기 유도
  3. 상단 전체 폭 `fixed` 헤더가 있으면 `margin.top`을 그 아래로 자동 보정 (`pdf_geometry.py` `table_id` KeyError도 함께 수정)
- **결과 (`LOW`, 5문서)**: `M0=1.00`, 5문서 평균 **0.3667** (`exam_1` 0.092, `paper_0` **0.447** [`M1=0.732`], `legal_0` 0.370 [`M1=0.755`], `resume_0` **0.507** [`M1=0.759`], `report_0` **0.418** [`M3=0.700`])

### 11) 민감도·산수 예시 + `$0` 반복 수치 보정 루프 (`b_grid_v2` → `b_grid_v3`)
- **방법**:
  - ReAct 프롬프트에 **변화량 민감도 예시**(10pt 1줄 ≈ 5.6mm, `lineSpacing` 10% ≈ 10줄당 3.5mm, `margin_delta.top` 이동량) 추가
  - ReAct에서도 그리드 오버레이 이미지를 함께 비교하고, 이후 추가 LLM 호출 없이(`$0`) 최대 2회 `렌더링 → dy_top/mean_dy 측정 → margin/lineSpacing 보정` 루프(`run_grid_numeric_calibration`) 실행
- **결과 (`LOW`, 3문서: `exam_1`, `legal_0`, `report_0`)**:
  - `egus05_b_grid_v2_low_1125` (ReAct `bounds` 오타로 1차 생성만 평가): `report_0` **0.559** (`M1=0.932`, `M3=0.692`, `M6=0.434` — 역대 최고), `exam_1` 0.079, `legal_0` 0.067
  - `egus05_b_grid_v3_low_1125` (오타 수정 후 ReAct + `$0` 수치 보정 정상 작동): `M0=1.00`, 3문서 평균 **0.3207** — **`legal_0` 0.413** (`|dy|` `51.86→5.23mm` 수렴, `M1=0.789`, `M7=0.456`), **`report_0` 0.465** (`M3=0.702`, `M6=0.448`), `exam_1` 0.084 (`SSIM=0.9191`, `M5=0.143`)

---

## 6. `LOW` 통일 기준 종합 비교

| 실험 | 방식 | 문서 수 | M0 통과율 | Overall 평균 |
|---|---|---|---|---|
| `egus05_h_direct_low_1125` | A안 Direct | 5 | 1.00 | 0.1241 |
| `egus05_h_cot_low_1125` | A안 CoT+규칙 | 5 | 0.80 | 0.1473 |
| `egus05_h_react_low_1125` | A안 CoT+ReAct | 5 | 1.00 | 0.2416 |
| `egus05_v4_full_low_1125` | B안 2-Pass+패치 ReAct | 3 | 1.00 | 0.2991 |
| `egus05_v4_best_low_1125` | B안 전체수정 ReAct | 3 | 1.00 | 0.3253 |
| `egus05_b_grid_low_1125` | **B안 + `--grid-frame` (5장르 전체)** | **5** | **1.00** | **0.3667** |
| `egus05_b_json_casefix_1125` | B안 + `case/default` 보정 | 3 | 1.00 | 0.3906 |
| `egus05_b_json_1124` | B안 기본 + ReAct | 3 | 1.00 | **0.4026** |

---

## 7. 새 채점기(`origin/main` `1322390`, 글자 우선 짝짓기) 기준 재평가 및 `gemini-3.5-flash-lite` (`MEDIUM`) 전체 벤치마크

### 1) 기존 `gemini-4-hydrogen` 결과 재평가 (`$0`)
- `egus05_b_grid_v3_neweval` (3문서): `M0=1.00`, Overall **0.4852** (`report_0` 0.646, `legal_0` 0.516, `exam_1` 0.294)
- `egus05_v4_full_low_neweval` (3문서): `M0=1.00`, Overall **0.4834** (`report_0` 0.647, `resume_0` 0.488, `exam_1` 0.315)
- `egus05_b_json_neweval` (3문서): `M0=1.00`, Overall **0.4769** (`resume_0` 0.595, `report_0` 0.566, `exam_1` 0.270)
- `egus05_b_grid_low_neweval` (5문서): `M0=1.00`, Overall **0.4695** (5문서 `LOW` 1위: `report_0` 0.627, `legal_0` 0.501, `resume_0` 0.478, `paper_0` 0.448, `exam_1` 0.294)
- `egus05_h_direct_low_neweval` (5문서): `M0=1.00`, Overall **0.4431** (`M1`은 높으나 `M5`가 `0.000~0.079` 수준)

### 2) `gemini-3.5-flash-lite` (`MEDIUM`) — `dev` 10문서 3종 비교
- `direct` (`egus05_fl_direct_med_dev`, 10문서): `M0=1.00`, Overall **0.1825** (`resume_5` 제외 9문서 평균 **0.1991**)
- `json` (`egus05_fl_json_med_dev`, 10문서): `M0=0.90`, Overall **0.2792** (`resume_5` 제외 9문서 평균 **0.3102**)
- `grid` (`egus05_fl_grid_med_dev`, `resume_5` 한글 COM 멈춤 제외 9문서): `M0=1.00`, Overall **0.3299** (`report_0` 0.496, `legal_0` 0.473, `resume_0` 0.449, `paper_5` 0.448, `exam_1` 0.294)

### 3) `gemini-3.5-flash-lite` (`MEDIUM`) — `test` 41문서 3종 비교

| 장르 | 문서 수 | `direct` (`M0` / Overall) | `json` (`M0` / Overall) | `grid` (`M0` / Overall) |
|---|---:|---:|---:|---:|
| `exam` | 9 | 1.00 / 0.2493 | 1.00 / **0.2533** | 1.00 / 0.2278 |
| `paper` | 8 | 0.88 / **0.3332** | 1.00 / 0.2907 | 1.00 / 0.2943 |
| `legal` | 8 | 1.00 / 0.3273 | 1.00 / 0.4034 | 1.00 / **0.4500** |
| `resume` | 8 | 1.00 / 0.1826 | 1.00 / **0.4064** | 0.62 / 0.1391 (`3건 M0=0`) |
| `report` | 8 | 0.88 / 0.2361 | 0.88 / 0.3958 | 1.00 / **0.5166** |
| **전체** | **41** | **0.95 / 0.2653** | **0.98 / 0.3476** | **0.93 / 0.3232** |

---

## 8. `gemini-3.5-flash-lite` (`MEDIUM`, `dev`) 전체 Ablation 및 최종 결론

### 1) `dev` 공통 9문서 (`resume_5` 제외) 전체 Ablation

| 실험 | 방식 | CoT | OCR | B안 JSON | Grid 틀 | ReAct | `$0` 보정 | M0 | **9문서 평균** | 10문서 평균 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `egus05_fl_direct_med_dev` | A안 Direct | X | X | X | X | X | X | 1.00 | **0.1991** | 0.1825 |
| `egus05_fl_cot_med_dev` | A안 CoT | O | X | X | X | X | X | 0.89 | **0.1818** | - |
| `egus05_fl_direct_ocr_med_dev` | A안 Direct+OCR | X | O | X | X | X | X | 0.89 | **0.2299** | 0.2434 (`resume_5=0.364`) |
| `egus05_fl_cot_ocr_med_dev` | A안 CoT+OCR+규칙 | O | O | X | X | X | X | 0.89 | **0.2412** | - |
| `egus05_fl_grid_nocot_dev` | B안 Grid (`No-CoT`) | X | O | O | O | X | O | **1.00** | **0.2780** | - |
| `egus05_fl_json_med_dev` | B안 JSON + ReAct | O | O | O | X | O | X | **1.00** | **0.3102** | 0.2792 |
| `egus05_fl_grid_med_dev` | **B안 Grid + CoT + ReAct** | O | O | O | O | O | O | **1.00** | **0.3299** | - |

### 2) 최종 결론
1. **A안(직접 XML) vs B안(중간 JSON → 결정론적 OWPML 매핑)**:
   - A안에서는 CoT만 추가 시 XML 부담으로 오히려 하락(`0.1991 → 0.1818`)했고, **로컬 OCR 근거(`direct_ocr` 0.2299 / `cot_ocr` 0.2412)** 가 실질적 상승을 만들었습니다.
   - B안 JSON으로 전환하자 **`M0=1.00` 안정성과 함께 `0.3102`(`test` 41문서 `0.3476`)** 로 크게 도약했습니다.
2. **B안 내에서의 CoT + ReAct + `--grid-frame` 시너지**:
   - `grid_nocot`(`0.2780`) 대비 **`grid + CoT + ReAct R1` (`0.3299`, +0.0519)** 이 뚜렷하게 높아, B안 골격 채우기에서는 `<reasoning>` 4단계 설계와 ReAct R1이 실제로 큰 역할을 합니다.
   - `test` 41문서에서도 `grid`는 `report`(**0.5166**)·`legal`(**0.4500**)에서 압도적 1위를 기록했고, `resume` 다행 표(`n_rows >= 6`)의 `M0=0` 방지를 위해 `flow` 배치(`Resume-Safe`)를 `grid_frame.py`에 반영했습니다.

---

## 9. 처음 보는 분을 위한 종합 가이드 (`gemini-3.5-flash-lite` `MEDIUM`, `dev` + `test` 전체)

### 1) 7가지 방식 한눈에 이해하기
모든 실험은 **동일한 모델(`gemini-3.5-flash-lite`, `--thinking-level MEDIUM`)** 과 **새 채점기(`origin/main` `1322390`, 글자 우선 짝짓기)** 기준으로 비교했습니다.

| 단계 | 방식 | 쉬운 설명 | CoT | OCR | B안 JSON | Grid 틀 | ReAct | `$0` 보정 |
|---:|---|---|---:|---:|---:|---:|---:|---:|
| 1 | `direct` | PDF 이미지만 보고 LLM이 HWPX 본문 XML을 직접 생성 (Baseline) | X | X | X | X | X | X |
| 2 | `cot` | `direct`에 "4단계로 생각한 뒤 XML 작성" 프롬프트(CoT)만 추가 | O | X | X | X | X | X |
| 3 | `direct_ocr` | CoT 없이 PDF 이미지 + 무료 로컬 OCR(`RapidOCR`+`PyMuPDF`) 텍스트/좌표 추가 | X | O | X | X | X | X |
| 4 | `cot_ocr` | 4단계 CoT + 로컬 OCR + OWPML XML 문법 규칙까지 모두 제공 | O | O | X | X | X | X |
| 5 | `grid_nocot` | **B안(중간 JSON)** + `10/20mm` 좌표 그리드·골격 틀, CoT/ReAct 없이 `$0` 수치보정만 수행 | X | O | O | O | X | O |
| 6 | `json` | **B안(중간 JSON → `json_to_hwpx.py` 결정론적 조립)** + CoT + ReAct 1라운드 | O | O | O | X | O | X |
| 7 | `grid` | B안 `json` + `10/20mm` 그리드 오버레이 + 실측 JSON 골격 틀 + ReAct + `$0` 수치보정 | O | O | O | O | O | O |

> **A안 vs B안 핵심 차이**:
> - **A안 (`direct` ~ `cot_ocr`)**: LLM이 복잡한 HWPX XML 태그를 직접 작성 → 문법 오류로 한글에서 안 열리는(`M0=0`) 위험이 있음.
> - **B안 (`grid_nocot`, `json`, `grid`)**: LLM은 내용·스타일·배치 **JSON**만 만들고, XML 조립과 ZIP 패키징은 Python(`json_to_hwpx.py`)이 결정론적으로 처리.

---

### 2) `dev` (9~10문서) · `test` (40~41문서) 장르별 상세 성적

#### A. `test` 데이터셋 (40~41문서) 장르별 Overall (`괄호: M0 통과율`)
| 방식 | `exam` (9) | `paper` (8) | `legal` (8) | `resume` (8) | `report` (8) | **전체 평균** |
|---|---:|---:|---:|---:|---:|---:|
| `direct` | 0.2493 (1.00) | 0.3332 (0.88) | 0.3273 (1.00) | 0.1826 (1.00) | 0.2361 (0.88) | 0.2653 (41) |
| `cot` | 0.0845 (1.00) | 0.2591 (0.88) | 0.3007 (1.00) | 0.1034 (1.00) | 0.1213 (0.86, 7) | 0.1729 (40) |
| `direct_ocr` | 0.2101 (1.00) | **0.3945** (1.00) | 0.3408 (0.88) | 0.1841 (0.86, 7) | 0.0730 (0.38) | 0.2412 (40) |
| `cot_ocr` | **0.2752** (1.00) | 0.3109 (0.88) | 0.3635 (1.00) | 0.1805 (0.75) | 0.1135 (0.62) | 0.2494 (41) |
| `grid_nocot` | 0.2285 (1.00) | 0.3280 (1.00) | 0.4221 (1.00) | 0.1914 (0.50) | 0.4840 (1.00) | 0.3283 (41) |
| `json` | 0.2533 (1.00) | 0.2907 (1.00) | 0.4034 (1.00) | **0.4064** (1.00) | 0.3958 (0.88) | **0.3476** (41) |
| `grid` | 0.2278 (1.00) | 0.2943 (1.00) | **0.4500** (1.00) | 0.1391 (0.62) | **0.5166** (1.00) | 0.3232 (41) |

#### B. `dev` 데이터셋 (9~10문서) 장르별 Overall (`괄호: M0 통과율`)
| 방식 | `exam` (2) | `paper` (2) | `legal` (2) | `resume` (1~2) | `report` (2) | **전체 평균** |
|---|---:|---:|---:|---:|---:|---:|
| `direct` | 0.0956 (1.00) | 0.3314 (1.00) | 0.3158 (1.00) | 0.0696 (1.00, 2) | 0.1000 (1.00) | 0.1825 (10) |
| `cot` | 0.1137 (0.50) | 0.3099 (1.00) | 0.2054 (1.00) | 0.1060 (1.00, 1) | 0.1358 (1.00) | 0.1818 (9) |
| `direct_ocr` | 0.1283 (1.00) | 0.3231 (1.00) | **0.3564** (1.00) | 0.2349 (1.00, 2) | 0.1742 (0.50) | 0.2434 (10) |
| `cot_ocr` | **0.2232** (1.00) | 0.4003 (1.00) | 0.2523 (1.00) | 0.0000 (0.00, 1) | 0.2094 (1.00) | 0.2412 (9) |
| `grid_nocot` | 0.1664 (1.00) | 0.4189 (1.00) | 0.2211 (1.00) | 0.3856 (1.00, 1) | 0.2518 (1.00) | 0.2780 (9) |
| `json` | 0.2171 (1.00) | 0.3814 (1.00) | 0.3318 (1.00) | 0.2074 (0.50, 2) | 0.2581 (1.00) | 0.2792 (10) |
| `grid` | 0.2160 (1.00) | **0.4340** (1.00) | 0.3442 (1.00) | **0.4494** (1.00, 1) | **0.2658** (1.00) | **0.3299** (9) |

---

### 3) 무엇이 무엇보다 우수했고, 왜 그런가? (핵심 근거)
1. **A안 내 비교: `direct` → `cot` (하락) → `direct_ocr` / `cot_ocr` (상승)**
   - `thinking=MEDIUM`이 이미 켜진 경량 모델에 프롬프트 CoT만 추가(`cot`)하면 장황한 추론 출력 때문에 정작 XML 태그가 깨지거나 누락되어 `test` 평균이 `0.2653 → 0.1729`로 떨어졌습니다.
   - 반면 **로컬 OCR 텍스트·좌표 근거**가 들어가면(`direct_ocr` 0.2412, `cot_ocr` 0.2494) 글자 정확도가 크게 살아나 `cot` 대비 `+0.07` 이상 회복됩니다.
2. **A안(`cot_ocr` 0.2494) → B안 `json` (0.3476, `test` 1위)**:
   - LLM이 직접 XML을 쓰지 않고 **중간 JSON만 생성**하도록 분리하자 `M0` 통과율이 `0.85 → 0.98`로 올라가고, `test` 41문서 평균이 **`+0.0982`** 뛰어 전체 1위를 차지했습니다.
3. **`json` (0.3476) vs `grid` (0.3232) / `grid_nocot` (0.3283)**:
   - `grid`는 `report`(**0.5166**)와 `legal`(**0.4500**)에서 `json`을 크게 앞섰고, `dev` 9문서에서도 **0.3299**로 1위였습니다.
   - 다만 `test` `resume`에서 `grid`가 복잡한 다행 이력서 표를 고정 슬롯(`fixed`)으로 묶으면서 `M0=0`이 3건(`resume_2/6/8`) 발생해 `resume` 평균이 `0.4064 → 0.1391`로 깎이면서 전체 41문서 평균은 `json`(0.3476)이 1위가 되었습니다.
   - 또한 **`grid_nocot`(0.3283)** 은 추가 LLM ReAct 호출 없이(`$0` 수치보정만 사용) `grid`(0.3232)와 대등하거나 소폭 높은 `test` 평균을 내 비용 효율이 뛰어났습니다.

---

### 4) 장르별 최고 방식과 그 이유 (`test` 41문서 기준)
- **`report` (보고서) — 최고: `grid` (`0.5166`, `M0=1.00`)**
  - *근거*: 보고서는 상단 배너·장식 표·다단·독립 표가 섞여 있는데, `10/20mm` 그리드 눈금과 `pdf_geometry` 실측 골격 틀이 영역 경계를 정확히 고정해 `direct`(0.2361) 대비 **2배 이상**, `json`(0.3958) 대비 **+0.1208** 높은 점수를 냈습니다.
- **`legal` (법률) — 최고: `grid` (`0.4500`, `M0=1.00`)**
  - *근거*: 조문·항목·표의 세로 밀림(`|dy|`)을 그리드 틀 + ReAct/수치보정이 안정적으로 잡아주어 `json`(0.4034)과 `direct`(0.3273)를 앞섰습니다.
- **`resume` (이력서) — 최고: `json` (`0.4064`, `M0=1.00`)**
  - *근거*: 이력서는 행·병합이 많은 복잡한 표가 핵심인데, `grid`처럼 표를 고정 `bbox` 슬롯에 묶으면 한글 2024 열기 실패(`M0=0`)가 발생하기 쉬우며, 유연하게 배치하는 `json`이 `M0=1.00`을 지키며 최고점을 기록했습니다.
- **`paper` (논문) — 최고: `direct_ocr` (`0.3945`, `M0=1.00`)**
  - *근거*: 논문은 2단 일반 문단 위주라 복잡한 표·글상자 틀 없이 OCR 텍스트·좌표 근거를 주고 XML 흐름대로 작성하는 방식이 가장 자연스럽게 맞았습니다. (`grid_nocot` 0.3280, `direct` 0.3332)
- **`exam` (시험지) — 최고: `cot_ocr` (`0.2752`, `M0=1.00`) · 차선 `json` (`0.2533`, `M0=1.00`)**
  - *근거*: 시험지는 좁은 2단 안에 40여 개 수식과 짧은 보기가 밀집해 있어, OCR 수식·텍스트 근거와 OWPML 수식 규칙을 함께 준 `cot_ocr`·`json`이 `cot`(0.0845) 대비 크게 앞섰습니다.




