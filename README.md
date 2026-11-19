# PDF to HWPX

한글 문서의 **PDF만 보고** 원본과 같은 모양의 **편집 가능한 HWPX**를 만드는 에이전트 평가 및 개발

- 확정 사항·지표 정의: [`docs/Plan.md`](docs/Plan.md)
- HWPX·한글 규칙: [`docs/hwpx xml rule.md`](docs/hwpx%20xml%20rule.md)
- 시행착오 기록: [`docs/실험 기록.md`](docs/실험%20기록.md)

---

## 1. 폴더 구조

```
├─ eval/          평가 도구
│   ├─ run_eval.py    실행 진입점
│   ├─ zonemap.py     구역 만들기
│   ├─ match.py       짝짓기
│   ├─ metrics.py     M0~M5, M7
│   ├─ m6.py          M6
│   ├─ render.py      한글 → PDF·PNG
│   ├─ ...
│   └─ tests/         지표 확인용 HWPX
├─ agents/        에이전트 (각자 agents/{이름}/)
├─ tools/         HWPX XML 도구, 보안 모듈 등록
├─ data/          split.json
├─ docs/
└─ results/       실험 결과
```

---

## 2. 환경 준비

### 2.1 필요한 것
- Windows
- 한글 2024 (버전: 13.0.0.645)
- Miniconda

### 2.2 Python 환경

```bat
conda create -n pdf_to_hwpx python=3.13 -y
conda activate pdf_to_hwpx
pip install -r requirements.txt
```

### 2.3 한글 보안 모듈 등록

1. Drive에서 `FilePathCheckerModuleExample.dll`을 받아 `tools\`에 둡니다
2. 저장소 폴더에서 실행
   ```bat
   tools\setup_hwp_module.bat
   ```
   마지막에 `FilePathCheckerModule    REG_SZ    C:\HwpAutomation\...dll`이 보이면 완료

---

## 3. 데이터

Drive 링크: **https://drive.google.com/drive/folders/1RorFu6IsUhtHSdaoM3KbIXdzg1yEXnjF?usp=drive_link**

```
data/
├─ split.json
├─ inputs/{문서}.pdf              
├─ 시험지(exam)/exam_0.hwpx …     
├─ 한글논문(paper)/ …
├─ 법률양식(legal)/ …
├─ 이력서(resume)/ …
└─ 보고서(report)/ …
```

- 51개 문서 (시험지 11, 나머지 유형 각 10), 문서마다 평가 쪽 1~2쪽
- 개발용 10개: 유형별 `_0`·`_5` (시험지는 `exam_1`·`exam_5`). 
- 평가용 41개:  최종 평가에서 한 번만 사용

---

## 4. 평가

### 4.1 과정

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

    classDef box fill:#FFFFFF,stroke:#64748B,stroke-width:1.5px,color:#0F172A
    classDef gt fill:#FFFFFF,stroke:#94A3B8,stroke-dasharray:4 3,color:#475569
    class IN,AG,PRED,Z,MA,MET box
    class GT gt
    style A fill:#F8FAFC,stroke:#E2E8F0,color:#475569
    style B fill:#F8FAFC,stroke:#E2E8F0,color:#475569
    style C fill:#F8FAFC,stroke:#E2E8F0,color:#475569
```

### 4.2 실행 (`eval/` 폴더에서)

처음 한 번은 정답끼리 비교해 모두 1.0이 나오는지 확인합니다 (약 6~7분, 정답 구역 캐시 `data/gt/` 생성).

```bat
python run_eval.py --exp selfcheck_dev --pred GT --split dev
```

실험 평가: 예측 HWPX를 `{문서}.hwpx`로 한 폴더에 모은 뒤

```bat
python run_eval.py --exp hslee_baseline_1120 --pred ..\results\hslee_baseline_1120\pred --split dev
```

| 옵션 | |
|---|---|
| `--only exam_1 paper_0` | 일부 문서만 |
| `--no-m6` | M6 건너뛰기 (빠름) |

결과는 `results/{실험 이름}/`에 생깁니다.

| 파일 | 내용 |
|---|---|
| `scores.csv` | 문서별 점수 |
| `summary.json` | 지표별·유형별 평균 |
| `meta.json` | 평가 조건 |
| `docs/{문서}.json` | 구역별 세부 결과 |

### 4.3 지표

| 지표 | 내용 | 구성 요소 |
|---|---|---|
| M0 | 한글에서 열림 (0이면 모두 0) | — |
| M1 | 글자 (1 − CER) | 내용 |
| M2 | 수식 (VisualString 토큰) | 내용 |
| M3 | 요소 종류와 소속 | 계층 |
| M4-a / M4-b | 모양 정의 일치 / 모양 공유 | 스타일 |
| M5 | 위치 (IoU) | 배치 |
| M6 | 문장 삽입 후 밀림 | 배치 |
| M7 | 표 TEDS, 그림 SSIM, 선 끝점 (τ = 5mm) | 배치 |

**Overall** = M0 × 평균(내용, 계층, 스타일, 배치).

---

## 5. 협업 규칙

- `이름/주제` 브랜치에서 작업하고 `main`에는 PR로 합칩니다
- `eval/`, `data/split.json`은 수정하지 않습니다
- 실험 이름: `{이름}_{방법}_{월일}`
- 결과는 `scores.csv`, `summary.json`, `meta.json`만 커밋합니다
- API 키는 `.env`에 둡니다

---

## 6. 문제 해결

| 증상 | 해결 |
|---|---|
| PDF 저장이 멈춤 / M0 = 0 | 자동으로 2번 재시도. 그래도 안 되면 `taskkill /f /im Hwp.exe` 후 `--only 문서` |
| 보안 모듈 등록 실패 | `tools\setup_hwp_module.bat` 다시 실행 |
| 정답 HWPX를 찾을 수 없음 | `data/` 폴더 이름 확인 |
| 정답 구역 다시 만들기 | `data/gt/{문서}/` 삭제 후 실행 |

---

## 7. HWPX XML 도구

```bat
python tools\unpack_hwpx.py 문서.hwpx 문서
python tools\xml_pretty.py 문서
python tools\xml_minify.py 문서
python tools\pack_hwpx.py 문서 결과.hwpx
```

탐색기의 "압축(ZIP) 폴더로 보내기"로 묶으면 한글이 열지 못하니 `pack_hwpx.py`를 씁니다.
