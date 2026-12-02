@AGENTS.md

# 프로젝트 안내 (Claude Code용)

한글 문서의 PDF만 보고 원본과 같은 모양의 **편집 가능한 HWPX**를 만드는 에이전트 시스템. 파이프라인은
`입력 PDF → (PDF 추출 도구) → 중간 산출물 JSON → (매핑 도구) → HWPX`, 평가는 정답 HWPX와 비교한 M0~M7.

## 대화 방식

- 답변은 **한국어**, 기본 **세 문장 이내**. 사용자가 자세히 요청할 때만 길게
- 한글 자동화·평가 실행은 사용자가 **Windows PC(cmd, conda 환경 `pdf_to_hwpx`)**에서 직접 함 → 실행할 명령과 확인할 것을 단계별로 안내하고, 붙여 준 출력을 해석
- 결정이 필요한 부분은 근거와 선택지를 짧게 제시하고 묻기. 사용자가 고른 방식은 `docs/Plan.md`에 기록
- 작업을 마치면 관련 문서를 갱신하고 커밋 메시지를 제안 (아래 형식)

## 커밋 메시지 제안

- `git commit`·`git push`는 실행하지 않음. 커밋은 사용자가 직접 하고, Claude는 메시지만 제안
- 제목은 AGENTS.md의 `타입: 한글 요약`. 제목 아래 한 줄 띄우고 본문을 써서 커밋만 보고 무엇을 바꿨고 무엇을 실험했는지 알 수 있게
  - 첫 문단: 왜, 무엇을 했는지 1~2문장
  - `[묶음]` 단위로 파일별 변경 내용: `- 경로: 무엇을 바꿨는지`
  - 마지막 줄: 확인한 방법과 결과 (테스트, 평가 점수, 한글에서 열림 등)
  - 아주 작은 변경(오타, 한 줄 설정)은 제목만

```text
feat: JSON → HWPX 매핑 도구와 스키마 v0.2 추가
중간 산출물 JSON(스키마 v0.2)을 받아 한글에서 열리는 HWPX를 만든다.
스타일은 먼저 정의하고 id로 참조하며, obs(PDF 관측값)는 XML에 넣지 않는다.

[스키마]
- mapping/schema/ir_v0.2.schema.json: 페이지·스타일·section·문단·항목 트리
- mapping/schema/example_v0.2.json: 표·그림·수식·각주·머리말 예시

[매핑 도구]
- mapping/ir2hwpx.py: 검증(참조·이름 중복), 정의 생성, 표·그림·도형·각주·머리말 변환

[문서]
- mapping/README.md: 사용법, JSON → XML 대응표

확인: example_v0.2.json 변환 → 한글 2024에서 열림, --check 오류 0
```

- 실험 결과(`exp`) 커밋은 본문에 코드 커밋 해시, 모델, 분할, M0 통과 수, Overall과 눈에 띄는 지표, 관찰 한 줄

## 문서 (이 저장소의 docs/가 기준)

| 파일 | 내용 |
|---|---|
| `docs/Plan.md` | 확정 사항: 파이프라인, 스키마 설계 방향, 데이터셋, 지표 정의, 미정 항목, 수정 기록 |
| `docs/평가지표 정의.md` | 짝짓기 규칙과 M0~M7·Overall 수식 (코드 기준) |
| `docs/hwpx xml rule.md` | 실험으로 확인한 HWPX XML 규칙 (표 3.11, 그림 3.12, 머리말 3.13, 각주 3.14, 번호 3.15, 글자 모양·탭 3.16, 개요·홀짝 머리말 3.17 등) |
| `docs/실험 기록.md` | 시행착오와 테스트 결과 (날짜순) |
| `docs/xml_inventory_dev.md` | 개발용 정답 10개에 나오는 XML 요소 집계 |
| `mapping/README.md` | 매핑 도구 사용법과 JSON → XML 대응표 |

새로 확인한 HWPX 규칙은 `hwpx xml rule.md`에, 테스트와 결과는 `실험 기록.md`에, 결정은 `Plan.md`에 남긴다.

## 지금 상태 (2026-11-25)

- 평가 도구 완료: 개발용 10개 자기 확인 모든 지표 1.0 (`results/selfcheck_dev/`, IoU 짝짓기 기준)
- 짝짓기를 글자 우선으로 변경 (2026-11-27, `eval/match.py`, Plan 4.1). WSL에서 정답 구역 캐시로 자기 확인 1.0, Windows `run_eval.py --pred GT` 재확인은 아직
- XML 규칙 실험 완료: 개발용 정답에 나오는 문법 확인 (바탕쪽·칸 영역·다각형·묶음 개체·OLE는 범위 밖, 감추기·새 번호는 낮은 우선순위)
- 중간 산출물 스키마 v0.3 (`mapping/schema/ir_v0.3.schema.json`, 2026-11-30: 수식 크기, 언어별 글꼴, 다각형, 타원 글상자, 둥근 모서리, 선 끝 모양, 시작 번호), 매핑 도구 (`mapping/ir2hwpx.py`)

## 다음 할 일

1. **왕복 검증**: `mapping/hwpx2ir.py`·`roundtrip.py` (2026-11-30). v0.2는 `results/hslee_roundtrip_1130/` (Windows 평가 완료: M0~M3·M4-b ≈1, M4-a 0, M5 0.001~0.43), v0.3은 `results/hslee_roundtrip_v03_1130/` (오프라인만). M5가 낮은 원인 분석과 v0.3 Windows 평가 남음
2. 한글에서 확인할 것: 수식 크기 대략값을 한글이 다시 계산하는지, 행 높이 생략 시 내용에 맞게 늘어나는지, 탭 폭 고정값(4000), 단 개수가 바뀌는 두 번째 section, 표·수식 문서에서 줄 배치를 비워도 되는지
3. PDF 추출 도구: `agents/hslee/draft.py`가 PDF에서 규칙으로 `ir.json` 초안을 만듦 (2026-12-01, `--draft`). 남은 것: 같은 높이에 나란히 놓인 표·상자, 각주, 수식 덩어리 나누기. 한글 PDF의 수식 글자는 PUA 코드(HyhwpEQ 글꼴)로 남아 있음
4. 에이전트 베이스라인: `agents/hslee/` — `run.py`(실험 러너) → `harness/agent.ts`(pi SDK, 준비 → LLM → 변환을 고정 순서로, 각 단계를 trajectory.html에 기록) + `pipeline.py`(고정 단계 Python). LLM only 실험 완료. 다음은 FastMCP로 모델용 도구 추가

## 꼭 지킬 결정

- 에이전트 실행 중 입력은 `data/inputs/*.pdf`만. 정답 HWPX·`data/gt/`·평가 점수 사용 금지
- `eval/`, `data/split.json`은 사용자와 합의 없이 고치지 않음. 평가용(test) 41개는 최종 평가에서 한 번만
- **M4-a는 엄격하게**: 글자·문단 모양 정의 전체 비교 (보이는 속성으로 좁히지 않음). 매핑 도구는 같은 내용의 정의를 합치지 않음
- 수식은 **한글 수식 스크립트**로 생성 (LaTeX 아님). 덩어리 규칙 주의: `x^2+1` = x의 (2+1)제곱
- 스타일은 먼저 정의하고 id로 참조, 같은 역할의 문단은 이름 있는 스타일(`name`)
- `obs`(관측값)는 XML에 넣지 않음. 고정 개체 위치만 `placement`로 XML에 들어감
- 미정: 영문 글꼴 따로 지정(`fontLatin`), 자기 피드백 도구

## HWPX 작성 핵심 규칙 (자세히는 rule 문서)

- ZIP: `mimetype` 맨 앞·무압축, 그림(BinData)도 무압축, 폴더째 압축 금지 (`tools/pack_hwpx.py`)
- 줄 배치(`linesegarray`)는 계산하지 않고 비움 → 한글이 다시 계산
- `hp:switch`의 case = 실제 HWPUNIT, default = 2배 (문단 여백·고정 줄간격·탭 위치)
- 단위: 1mm = 7200/25.4 HWPUNIT, 1pt = 100
- 표: 칸마다 크기, 병합으로 가려진 칸은 생략, 맞닿은 변은 양쪽 칸에 같은 테두리, 표 바깥 테두리도 가장자리 칸 변
- 정의 번호(charPr·paraPr·글꼴)는 한글이 저장할 때 다시 매김 → 번호가 겹치지 않고 참조만 맞으면 됨
- 머리말·꼬리말·쪽 번호는 적용을 시작하는 쪽 첫 문단의 run 안 컨트롤

## 환경

- **Windows (conda `pdf_to_hwpx`, Python 3.13)**: 평가, 한글 자동화(COM, 한글 2024 13.0.0.645), 보안 모듈 `FilePathCheckerModule` 등록 필요
- **WSL (uv)**: 에이전트 개발. 한글 COM은 동작하지 않음 → 필요하면 Windows 쪽 python.exe를 불러 씀
- 한글이 PDF 저장에서 멈추면 `taskkill /f /im Hwp.exe` (평가 코드는 2번까지 자동 재시도)
- 데이터(정답 HWPX, 입력 PDF)는 `.gitignore` 대상. Google Drive로 공유
