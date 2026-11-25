# agents/egus05 — CoT/ReAct 프롬프트 · 로컬/외부 OCR · 벡터 기하 기반 HWPX 복원 에이전트

## 아키텍처 모듈 구성 (Phase 1 ~ Phase 4 완료)

| 모듈 | 역할 |
|---|---|
| `pdf_geometry.py` | **[Phase 2]** PDF 벡터 드로잉(`get_drawings`) 기반 인접 표 자동 병합(`merge_adjacent_tables`), 한글 장식 표/번호 박스 탐지(`decorative_tables`), 벡터 차트 클러스터링 300 DPI 크롭, 독립 구분선·밑줄·1/2단 거터 실측 |
| `equation_engine.py` | **[Phase 1]** PDF 내 `HancomEQN`/PUA 수식 실측 `bbox` 추출, LaTeX→한글 수식 문법 정규화(`{A} over {B}`, `LEFT {`, 덩어리 경계 보호), 인라인 수식 동적 HWPUNIT 크기 산출 |
| `ocr_upstage.py` | **[3번 OCR]** Upstage Document Parse API + 무료 로컬 `RapidOCR/pymupdf4llm` 자동 폴백, 차트 내부 라벨 텍스트 본문 제외 마스크, 줄 단위 압축 컨텍스트 생성 및 캐싱 |
| `prompts_json.py` | **[Phase 3 & 4]** 2-Pass 역할 분리 프롬프트(Pass 1 골격/역할 분류 → Pass 2 정밀 JSON 생성) + 경량 JSON 파라미터 패치형 ReAct 프롬프트 |
| `json_to_hwpx.py` | **[B안 매핑기]** 중간 JSON(`v0.1`) → `header.xml`(한글 표준 `lineSpacing` 스냅, 셀 `fillColor`/`borderStyle` `borderFill` 자동 등록) + `section0.xml`(표 셀 내부 `<hp:pic>`, 인라인 수식 실측 `sz`, `columnBreak`) + `apply_json_patch()` |
| `self_feedback.py` | **[Phase 4]** 입력 PDF vs 예측 PDF 정량 관측(쪽 수, 120 DPI 흑백 페이지 SSIM, 앵커 `|dy|`) + Strict Hill-Climbing 채택 게이트(`is_better_layout`, 정답 미사용) |
| `prompts.py` · `hwpx_packager.py` | **[A안 직접 XML]** 비교 실험(Ablation)용 직접 XML 생성 파이프라인 |
| `llm_client.py` · `run_agent.py` | Claude / GPT / Gemini 공통 멀티모달 래퍼 및 통합 실행기 |

---

## 권장 실행 명령어 (Phase 1~4 전체 적용)

```bat
:: 1) 추천 풀 파이프라인 (B안 JSON + 벡터 기하/로컬 OCR + 2-Pass + 패치형 ReAct 2라운드 + SSIM Hill-Climbing)
python agents\egus05\run_agent.py ^
  --exp egus05_v4_full ^
  --provider gemini ^
  --model gemini-4-hydrogen ^
  --thinking-level MEDIUM ^
  --format json ^
  --two-pass ^
  --ocr-backend local ^
  --refresh-ocr ^
  --react-rounds 2 ^
  --only exam_1 resume_0 report_0

:: 2) 공식 평가 실행 (eval/ 폴더에서)
cd eval
python run_eval.py --exp egus05_v4_full --pred ..\results\egus05_v4_full\pred --only exam_1 resume_0 report_0
```

* 비용을 아끼려면 `--thinking-level LOW` 또는 `--two-pass` 생략, `--react-rounds 1`로 조절할 수 있습니다.
* `--refresh-ocr`은 새 벡터 기하 캐시(`ocr_local_v2.json`)를 생성할 때 최초 1회만 주면 이후 재사용됩니다.
