# sun — direct / cot / ocr 비교 실험

PDF와 프롬프트만으로 모델(Gemini)이 HWPX의 `header.xml`·`section0.xml`을 직접 쓰게 하고, 프롬프트 방식 하나씩만 바꿔 효과를 따로 본다.

| 실험 | 바꾼 것 하나 | 프롬프트 |
|---|---|---|
| 1 `direct` | 없음 (PDF + 단순 프롬프트) | `prompts/direct.md` |
| 2 `cot` | 1번 + 문서 구조를 먼저 분석(`<analysis>`)하고 나서 작성 | `prompts/cot.md` |
| 3 `ocr` | 1번 + 외부 OCR(네이버 CLOVA OCR General) 결과를 입력에 추가 | `prompts/ocr.md` + `ocr.py` |

- 모델: `gemini-3.6-flash`, thinking `MEDIUM` (세 실험 동일, 무료 등급 키). 처음엔 팀원과 같은 `gemini-4-hydrogen`을 쓰려 했으나 무료 등급에서 503(혼잡)이 계속돼 바꿈 (`--model`로 변경 가능). `docs/hwpx xml rule.md`는 프롬프트에 넣지 않음
- 입력: `data/inputs/{문서}.pdf`만 (Gemini에 PDF 원본을 그대로 첨부). 정답 HWPX·`data/gt/`·평가 점수는 읽지 않음
- 출력: `results/{실험 이름}/pred/{문서}.hwpx`, 과정 `results/{실험 이름}/work/{문서}/`, 요약 `results/{실험 이름}/agent_log.json`

## 파일

| 파일 | 역할 |
|---|---|
| `run.py` | 실행기. 문서마다 PDF → 모델 → 추출·검사 → HWPX |
| `llm.py` | Gemini 호출 (스트리밍, 오류 시 3회 재시도, 토큰·추정 비용 기록) |
| `hwpx_build.py` | 응답에서 두 XML 추출 → 검사 → 손질 → `mapping/template/blank.hwpx`에 끼워 `tools/pack_hwpx.py`로 묶음 |
| `ocr.py` | 실험 3용 CLOVA OCR 호출과 캐시(`cache/ocr/`), 프롬프트용 텍스트 변환 |
| `prompts/*.md` | 시스템 프롬프트 |

세 실험에 똑같이 적용되는 포장 단계(모양 규칙은 아님):
1. 검사: XML 문법, `section0.xml`의 `charPrIDRef`·`paraPrIDRef`·`borderFillIDRef`·`styleIDRef`가 `header.xml`에 있는지. 실패하면 문제 목록을 돌려주고 1번 다시 요청(`--max-retries`)
2. 손질: `header.xml`의 `itemCnt`·`fontCnt`를 실제 개수로, `section0.xml`의 `linesegarray` 내용 비움(한글이 다시 계산)

## 준비 (Mac)

```bash
pip install -r agents/sun/requirements.txt
```

저장소 맨 위 `.env` (커밋 안 됨):

```
GEMINI_API_KEY=...
CLOVA_OCR_INVOKE_URL=https://....apigw.ntruss.com/custom/v1/.../general   # 실험 3
CLOVA_OCR_SECRET=...                                                        # 실험 3
```

CLOVA OCR은 네이버 클라우드 콘솔에서 General 도메인을 만들고 API Gateway를 연동해 호출 URL과 Secret을 받는다. 표 추출을 쓰려면 도메인 설정의 "표 추출"을 켠다.

## 실행 (저장소 맨 위에서)

```bash
# 프롬프트만 만들어 확인 (모델 호출 없음)
python agents/sun/run.py --variant direct --exp tmp_dry --docs exam_1 --dry-run

# 실험 1: 처음 5개 → 나머지 5개
python agents/sun/run.py --variant direct --exp sun_direct_1126
python agents/sun/run.py --variant direct --exp sun_direct_1126 --docs rest

# 실험 2, 3 (1번이 끝난 뒤)
python agents/sun/run.py --variant cot --exp sun_cot_1126
python agents/sun/run.py --variant ocr --exp sun_ocr_1126
```

`--docs`: `first5`(기본) | `rest` | `dev` | 문서 이름들. 이미 만든 pred는 건너뛰며 `--overwrite`로 다시 만든다. test 문서는 `--final-test` 없이는 거부.

## 평가 (Windows, `eval/`에서)

```bat
python run_eval.py --exp sun_direct_1126 --pred ..\results\sun_direct_1126\pred --split dev --only exam_1 paper_0 legal_0 resume_0 report_0
```

## 기록

`agent_log.json`의 문서별 `seconds`, `calls[].input_tokens/output_tokens/thinking_tokens/cost_usd`가 노션 "문서당 시간·비용". `cost_usd`는 유료 요금표 기준 추정치(무료 등급 키면 실제 청구 0).
