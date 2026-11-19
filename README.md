# PDF → HWPX 복원

한글(한컴오피스)로 만든 문서의 **PDF만 보고**, 원본과 같은 모양이면서 **편집 가능한 HWPX**를 만드는 에이전트 시스템을 실험하는 저장소입니다.
이 저장소에는 지금 **평가 도구**와 **HWPX XML 실험 도구**가 있고, 중간 산출물(JSON) → HWPX 매핑 도구는 추후 추가됩니다.

- 확정 사항·지표 정의: [`docs/Plan.md`](docs/Plan.md)
- 실험으로 확인한 HWPX·한글 규칙: [`docs/hwpx xml rule.md`](docs/hwpx%20xml%20rule.md)
- 시행착오·테스트 기록: [`docs/실험 기록.md`](docs/실험%20기록.md)

> 비공개 저장소입니다. 데이터(원본 HWPX, 입력 PDF)는 저작권 문제로 저장소에 올리지 않고 Google Drive로 공유합니다.

---

## 1. 폴더 구조

```
├─ eval/                 평가 도구 (수정 금지, 바꿀 일이 있으면 PR로)
│   ├─ run_eval.py       ← 실행 진입점: 예측 HWPX 폴더 → 문서별 M0~M7 + Overall
│   ├─ zonemap.py        HWPX → 요소별 구역 (색칠 → 한글 PDF → PDF 색 값)
│   ├─ metrics.py        M0·M1·M2·M3·M4·M5·M7,  m6.py  M6
│   ├─ render.py         한글로 PDF·PNG 만들기,  render_gt.py  정답 렌더링·입력 PDF 만들기
│   ├─ colorize.py, zones.py, match.py, hwpx_parse.py, equations.py, objsim.py, check_layout.py
│   └─ tests/            지표 확인용 문서 (정답 / 일부러 바꾼 예측 / 깨진 파일)
├─ tools/                HWPX XML 실험 도구
│   ├─ unpack_hwpx.py, pack_hwpx.py     HWPX 풀기·다시 묶기 (묶는 규칙: docs/hwpx xml rule.md 0.5)
│   ├─ xml_pretty.py, xml_minify.py     XML 들여쓰기·한 줄로 되돌리기
│   ├─ check_eq.py                      수식 VisualString 실험
│   └─ setup_hwp_module.bat             한글 보안 모듈 등록 (2.3)
├─ data/                 (split.json만 저장소에 있음, 나머지는 Drive에서 받기)
├─ docs/                 문서
└─ results/{실험 이름}/  실험 결과 (scores.csv, summary.json, meta.json)
```

---

## 2. 환경 준비 (Windows)

### 2.1 필요한 것
- Windows + **한글(한컴오피스)**. 기준 환경은 **한글 2024 13.0.0.645**, 렌더링 DPI 300
  - 한글 버전이 다르면 줄 배치가 조금 달라질 수 있습니다. 개발 중에는 각자 PC로 돌리고, **보고용 최종 점수는 기준 PC에서** 냅니다
- Python 3.13 (확인한 버전)

### 2.2 Python 환경 (Miniconda)

팀 전원이 같은 Python 버전을 쓰도록 Miniconda로 맞춥니다 (기준 PC도 conda 환경 `pdf_to_hwpx`).

```bat
conda create -n pdf_to_hwpx python=3.13 -y
conda activate pdf_to_hwpx
pip install -r requirements.txt
```


### 2.3 한글 보안 모듈 등록 (한 번만)

자동화로 한글이 파일을 열 때 "접근 허용" 창이 뜨지 않게 하는 모듈입니다. **등록하지 않으면 평가 중에 확인 창이 계속 떠서 멈춥니다.**

1. 보안 모듈 `FilePathCheckerModuleExample.dll`을 Google Drive(데이터와 같은 곳)에서 받습니다. 원본은 한컴디벨로퍼의 한/글 오토메이션 보안 모듈 예제이며, DLL은 저장소에 올리지 않습니다 (`.gitignore`의 `*.dll`)
2. 받은 DLL을 저장소의 `tools\` 폴더나 저장소 맨 위 폴더에 두고, 저장소 폴더에서 실행합니다 (관리자 권한 필요 없음)
   ```bat
   tools\setup_hwp_module.bat
   ```
   DLL을 다른 곳에 두었다면 경로를 붙입니다: `tools\setup_hwp_module.bat C:\Downloads\FilePathCheckerModuleExample.dll`
3. 스크립트가 하는 일: DLL을 `C:\HwpAutomation\`에 복사 → 레지스트리 `HKCU\SOFTWARE\HNC\HwpAutomation\Modules`에 값 이름 `FilePathCheckerModule`로 등록 → 등록 결과 출력. 마지막에 `FilePathCheckerModule    REG_SZ    C:\HwpAutomation\FilePathCheckerModuleExample.dll` 이 보이면 됩니다

<details><summary>스크립트 없이 직접 등록할 때</summary>

DLL을 `C:\HwpAutomation\`에 둔 뒤 cmd에서:
```bat
reg add "HKCU\SOFTWARE\HNC\HwpAutomation\Modules" /v FilePathCheckerModule /t REG_SZ /d "C:\HwpAutomation\FilePathCheckerModuleExample.dll" /f
reg query "HKCU\SOFTWARE\HNC\HwpAutomation\Modules"
```
</details>

> 값 이름은 모든 스크립트의 기본값(`--module-name FilePathCheckerModule`)과 **같아야** 합니다. 다르면 "보안 모듈 등록 실패" 경고가 뜹니다.

---

## 3. 데이터

### 3.1 받기
Google Drive 링크: **(관리자가 공유한 링크)** — 정답 HWPX, 입력 PDF, 보안 모듈 DLL

받은 파일을 `data/` 아래에 이 구조 그대로 둡니다 (폴더 이름의 괄호 안 영문을 스크립트가 찾습니다).

```
data/
├─ split.json                 (저장소에 있음)
├─ inputs/{문서}.pdf          입력 PDF: 정답의 평가 쪽만 잘라낸 것  ← 에이전트가 쓰는 유일한 입력
├─ 시험지(exam)/exam_0.hwpx … exam_10.hwpx
├─ 한글논문(paper)/paper_0.hwpx …
├─ 법률양식(legal)/legal_0.hwpx …
├─ 이력서(resume)/resume_0.hwpx …
└─ 보고서(report)/report_0.hwpx …      정답 HWPX (평가에만 사용)
```

`data/gt/`(정답 구역 캐시)는 평가를 처음 돌릴 때 자동으로 만들어집니다.

### 3.2 분할과 규칙 (`data/split.json`)
- 51개 문서: 시험지 11, 논문·법률·이력서·보고서 각 10. 문서마다 평가 쪽은 1~2쪽 (`pages`, `null` = 문서 전체)
- **개발용 10개**: exam_1, exam_5, paper_0, paper_5, legal_0, legal_5, resume_0, resume_5, report_0, report_5
- **평가용 41개**: 나머지. 실험 전에 고정하고 **최종 평가에서 한 번만** 사용

**꼭 지킬 것 (실행과 평가의 분리)**
- 에이전트 실행 중 입력은 **`data/inputs/`의 PDF만**. 정답 HWPX를 열거나 평가 지표를 피드백으로 쓰지 않습니다
- 자기 피드백은 "예측 HWPX를 PDF로 만들어 입력 PDF와 비교"처럼 정답 없이 얻는 신호만 씁니다

---

## 4. 평가 실행

모든 명령은 `eval/` 폴더에서 실행합니다.

### 4.0 평가 과정 한눈에 (문서 1개 기준)

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "15px", "lineColor": "#64748B", "primaryTextColor": "#0F172A"}}}%%
flowchart LR
    subgraph A["① 입력"]
        IN["입력 PDF"] --> AG["에이전트"] --> PRED["예측 HWPX"]
    end
    subgraph B["② 중간 과정"]
        Z["구역 만들기<br/><small>요소마다 색을 칠해 렌더링</small>"] --> MA["짝짓기<br/><small>예측 요소 ↔ 정답 구역</small>"]
    end
    subgraph C["③ 평가지표"]
        MET["M0 열림<br/>M1 글자<br/>M2 수식<br/>M3 계층<br/>M4 스타일<br/>M5 위치<br/>M6 문장 삽입<br/>M7 개체"]
    end
    GT["정답 HWPX"] --> Z
    PRED --> Z
    MA --> MET

    classDef inp fill:#FFFFFF,stroke:#64748B,stroke-width:1.5px,color:#0F172A
    classDef mid fill:#FFFFFF,stroke:#64748B,stroke-width:1.5px,color:#0F172A
    classDef met fill:#FFFFFF,stroke:#64748B,stroke-width:1.5px,color:#0F172A
    classDef gt fill:#FFFFFF,stroke:#94A3B8,stroke-dasharray:4 3,color:#475569
    class IN,AG,PRED inp
    class Z,MA mid
    class MET met
    class GT gt
    style A fill:#F8FAFC,stroke:#E2E8F0,color:#475569
    style B fill:#F8FAFC,stroke:#E2E8F0,color:#475569
    style C fill:#F8FAFC,stroke:#E2E8F0,color:#475569
```

- 에이전트는 **입력 PDF만** 봅니다. 정답 HWPX는 평가 단계에서만 쓰입니다
- 정답 구역은 처음 한 번 만들어 `data/gt/`에 저장해 두고 다음부터 다시 씁니다 (예측 쪽은 매번 새로 만듦)
- 색을 칠한 문서는 구역을 찾는 데만 쓰고, 지표는 원래 HWPX의 XML 내용(글자, 수식, 모양)과 짝지은 결과로 계산합니다
- 문서별로 어떤 구역이 어떻게 짝지어졌고 어디서 감점됐는지는 `docs/{문서}.json`에서 볼 수 있습니다


### 4.1 처음 한 번: 자기 확인
정답을 예측 자리에 그대로 넣어 **모든 지표가 1.0**인지 확인합니다. 정답 구역 캐시(`data/gt/`)도 이때 만들어집니다 (개발용 10개 약 6~7분).

```bat
cd eval
python run_eval.py --exp selfcheck_dev --pred GT --split dev
```

마지막 줄이 `M0 통과율 1.00, Overall 평균 1.0` 이면 정상입니다. 기준 PC 결과는 `results/selfcheck_dev/`에 있습니다.

### 4.2 실험 평가
1. 예측 HWPX를 `{문서}.hwpx` 이름으로 한 폴더에 둡니다 (예: `results/hslee_baseline_1120/pred/exam_1.hwpx`)
2. 평가
   ```bat
   python run_eval.py --exp hslee_baseline_1120 --pred ..\results\hslee_baseline_1120\pred --split dev
   ```
   - `--only exam_1 paper_0`: 일부 문서만
   - `--no-m6`: M6(문장 넣고 다시 렌더링)를 건너뛰어 빠르게 확인
3. 결과: `results/{실험 이름}/`
   | 파일 | 내용 |
   |---|---|
   | `scores.csv` | 문서별 M0~M7, Overall (해당 없는 지표는 빈칸), CER 등 |
   | `summary.json` | 지표별·유형별 평균, M0 통과율 |
   | `meta.json` | 평가 날짜, 한글 버전, DPI, τ, 문서 목록 |
   | `docs/{문서}.json` | 구역별 세부 결과 (어디서 틀렸는지) |
   | `work/` | 렌더링 중간 파일 (저장소에 올리지 않음) |

예측 파일이 없거나 한글에서 열리지 않으면 그 문서는 M0 = 0 이고 모든 지표가 0 입니다.

### 4.3 지표 요약 (자세한 정의: `docs/Plan.md` 4장)

모든 지표는 0~1, 클수록 좋음. 정답 HWPX의 요소마다 색을 칠해 렌더링한 **구역**에 예측 요소를 짝지어 채점합니다.

| 지표 | 무엇을 보나 | 구성 요소 |
|---|---|---|
| M0 | 한글에서 열려 렌더링되는가 (0이면 모든 지표 0) | — |
| M1 | 글자 (1 − CER) | 내용 |
| M2 | 수식 (한글 VisualString 토큰 편집 거리) | 내용 |
| M3 | 요소 종류와 소속 (문단·표·칸·글상자…) | 계층 |
| M4-a / M4-b | 글자·문단 모양 정의 일치 / 같은 모양을 같은 구역끼리 공유하는가 | 스타일 |
| M5 | 위치 (구역 IoU) | 배치 |
| M6 | 문장 한 줄을 넣었을 때 정답과 같이 밀리는가 | 배치 |
| M7 | 표(TEDS)·그림(SSIM)·선(끝점 거리, τ = 5mm)·도형 | 배치 |

**Overall** = M0 × 평균(내용, 계층, 스타일, 배치). 해당 없는 지표(예: 수식 없는 문서의 M2)는 빼고 평균합니다.

---

## 5. 협업 규칙

- **브랜치**: 각자 `이름/주제` 브랜치에서 작업 (예: `hslee/baseline`). `main`에는 PR로만 합칩니다
- **수정 금지**: `eval/`, `data/split.json`. 고칠 일이 있으면 이슈나 PR로 먼저 논의합니다 (모두가 같은 기준으로 채점해야 하므로)
- **실험 이름**: `{이름}_{방법}_{월일}` (예: `hslee_baseline_1120`)
- **결과 올리기**: `results/{실험 이름}/`의 `scores.csv`, `summary.json`, `meta.json` 3개만 커밋합니다 (예측 HWPX와 `work/`는 올리지 않음)
- **비밀 정보**: API 키는 `.env`에 두고 커밋하지 않습니다 (`.gitignore`에 있음)

---

## 6. 자주 생기는 문제

| 증상 | 해결 |
|---|---|
| `PDF가 60초 안에 써지지 않음` / 렌더링 실패로 M0 = 0 | 한글이 가끔 PDF 저장에서 멈춥니다. 스크립트가 한글을 다시 켜서 2번까지 재시도합니다. 그래도 실패하면 `taskkill /f /im Hwp.exe` 후 그 문서만 다시 (`--only 문서`) |
| `보안 모듈 등록 실패` 경고 / 접근 허용 창이 뜸 | `tools\setup_hwp_module.bat`을 다시 실행 (2.3) |
| `정답 HWPX를 찾을 수 없음` | `data/` 폴더 구조와 이름(`시험지(exam)/exam_1.hwpx`)을 3.1과 비교 |
| 숨어 있는 한글이 계속 남음 | `taskkill /f /im Hwp.exe` |
| 정답 구역을 새로 만들고 싶음 (한글 버전이 바뀌었을 때 등) | `data/gt/{문서}/` 폴더를 지우고 다시 실행 |

---

## 7. HWPX XML 실험 도구 (`tools/`)

```bat
python tools\unpack_hwpx.py 문서.hwpx 문서           HWPX를 폴더로 풀기
cd 문서의_상위폴더
python ..\tools\xml_pretty.py 문서                     XML 들여쓰기 (읽기 좋게)
python ..\tools\xml_minify.py 문서                     한 줄로 되돌리기 (묶기 전에)
python tools\pack_hwpx.py 문서 결과.hwpx             다시 묶기 (mimetype 맨 앞·무압축)
```

**Windows 탐색기의 "압축(ZIP) 폴더로 보내기"로 묶으면 한글이 열지 못합니다.** 반드시 `pack_hwpx.py`를 씁니다.
