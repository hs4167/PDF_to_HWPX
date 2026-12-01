# hslee — pi SDK 하네스 에이전트

[pi](https://pi.dev)의 SDK(`@earendil-works/pi-coding-agent` 1.6.0)를 라이브러리로 써서 입력 PDF → 중간 산출물 JSON(스키마 v0.2) → HWPX를 만든다.
지금 단계: **LLM만** (커스텀 도구 없음, pi 기본 도구 read/write/edit만). 다음 단계에서 하네스에 도구를 붙인다.

```
run.py (Python, 실험 진입점) ─ 문서 목록 · config.json · agent_log.json
 └ node harness/agent.ts <config.json>      ← 문서마다 프로세스 하나, 아래를 고정 순서로 (LLM이 부르거나 건너뛸 수 없음)
    1. 준비      python pipeline.py prepare   저장소 밖 작업 폴더에 input.pdf · page_k.png · page_k.json · schema.json · example.json
    2. LLM 실행  pi SDK session.prompt()      모델·도구(read·write·edit + MCP check_ir)·가드·시스템 프롬프트를 코드로 구성 → ir.json
    3. 변환      python pipeline.py convert   그림 crop: → PNG, mapping/ir2hwpx.py → results/{exp}/pred/{doc}.hwpx (LLM이 어떻게 끝나든 항상)
    4. 기록      각 단계를 세션에 [pipeline:prepare] [pipeline:convert] [pipeline:summary]로 남김 → trajectory.html
```

`trajectory.html` 한 파일에서 준비 → LLM 차례들 → 변환 결과(오류 목록) → 단계별 시간·토큰·비용 요약을 차례로 볼 수 있다.
`[pipeline:prepare]`는 LLM 실행 앞에 있으므로 모델 입력에도 들어간다 (2026-11-28부터, 그 전 LLM only 실험에는 없음).

## 설치 (WSL)

```bash
cd agents/hslee/harness && npm install --ignore-scripts && cd -      # Node 22.19 이상, pi SDK 1.6.0 (package-lock.json 고정)
uv run --with-requirements agents/hslee/requirements.txt python -c "import pymupdf"   # 파이썬 패키지 확인
```

저장소 맨 위 `.env` (커밋 안 됨): `ANTHROPIC_API_KEY=...`, `OPENROUTER_API_KEY=...`

모델 이름 확인은 전역 pi CLI로 (실행에는 쓰지 않음):

```bash
PI_CODING_AGENT_DIR=agents/hslee/pi pi --list-models sonnet
```

## 실행 (저장소 맨 위에서)

```bash
R="uv run --with-requirements agents/hslee/requirements.txt agents/hslee/run.py"
$R --exp tmp_dry --docs resume_0 --dry-run                                          # 작업 폴더·하네스 설정만 확인
$R --exp hslee_compare_1130 --toolset compare --provider openrouter --model google/gemma-4-31b-it:free --docs resume_0   # 한 문서 (무료 모델)
$R --exp hslee_compare_1130 --toolset compare --provider openrouter --model google/gemma-4-31b-it:free             # dev 10개 (무료 모델)
```

| 옵션 | 기본값 | 내용 |
|---|---|---|
| `--provider`, `--model` | (필수) | pi의 provider와 모델 id |
| `--thinking` | `medium` | off · minimal · low · medium · high · xhigh · max |
| `--toolset` | `check` | 모델이 쓰는 도구. `files` = read·write·edit, `check` = + `check_ir`, `compare` = + `check_ir`·`compare_pdf`, `render` = + `check_ir`·`render_pdf` (MCP, Windows 한글 필요) |
| `--prompt` | `base` | `prompts/{이름}.md` |
| `--dpi` | 300 | 에이전트에 보여 줄 쪽 이미지 DPI |
| `--timeout` | 1800 | LLM 실행 제한(초). 넘으면 세션을 중단하고 (`stopReason: timeout`) 변환은 그대로 진행 |
| `--jobs` | 1 | 동시에 처리할 문서 수. 화면 진행 줄 앞에 `[문서]`가 붙고 문서마다 `progress.log`에도 남음. 무료 모델은 429가 늘 수 있어 2~3 권장. 한글 렌더링은 담당 프로세스가 차례로 처리하므로 충돌 없음 |
| `--stagger` | 15 | 동시 실행 때 처음 문서들 사이 시작 간격(초), 요청이 한꺼번에 몰리지 않게 |
| `--retries` | 8 | 모델 호출 오류(429 등) 재시도 횟수 |
| `--split test` | 거부 | `--final-test`를 함께 줘야 실행 |

실행 중에는 도구 호출이 한 줄씩 보인다 (`#차례 도구 경로`, 가드 차단은 `[guard]`).
평가는 Windows cmd (`eval/`): `python run_eval.py --exp {실험} --pred ..\results\{실험}\pred --split dev`

## 파일

| 파일 | 내용 |
|---|---|
| `run.py` | 실험 러너 (문서 목록, 하네스 설정·호출, 기록 정리, `agent_log.json`) |
| `harness/agent.ts` | 문서 하나를 준비 → LLM → 변환까지 고정 순서로 실행하고 세션에 기록. 설정은 `config.json` 하나로 받음 |
| `render.py`, `render_daemon.py` | `render_pdf` 구현: WSL에서 Windows conda 파이썬(`pdf_to_hwpx`, 경로는 `PDF2HWPX_WIN_PYTHON`)으로 렌더링 담당 프로세스를 띄움. 담당 프로세스가 한글을 **한 번만** 숨김 상태로 켜 두고 요청을 차례로 PDF로 만듦 (렌더링마다 켜면 창이 포커스를 가져가 전체 화면 프로그램이 내려감). 30분(`PDF2HWPX_RENDER_IDLE`, 초) 동안 요청이 없으면 한글을 닫고 종료. 다른 한글 창은 건드리지 않음. 수동 종료: `python agents/hslee/render.py --stop` |
| `mcp/server.py` | 모델용 도구 MCP 서버 (FastMCP, stdio). 하네스가 문서마다 띄움. 도구 `check_ir` |
| `pipeline.py` | 고정 단계의 Python 코드: `prepare`(작업 폴더·쪽 이미지·쪽 정보 JSON·사용자 메시지), `convert`(그림 잘라내기·ir2hwpx), `check`(임시 폴더에서 변환해 보기, check_ir가 씀). 결과는 JSON 한 줄 |
| `harness/package.json`, `package-lock.json` | pi SDK 버전 고정 (`node_modules/`는 커밋 안 함) |
| `extensions/sandbox_guard.ts` | `createSandboxGuard({root, allowed, onBlock})`: 작업 폴더 밖 경로·허용 외 도구 차단 |
| `prompts/base.md` | 시스템 프롬프트 (기본, `page_k.json` 설명 포함) |
| `prompts/llm_only.md` | 쪽 이미지만 주던 때의 프롬프트 (`hslee_llmonly_1125_*` 재현용) |
| `pi/` | pi 인증·모델 캐시 폴더 (자동 생성, 커밋 안 함) |

`results/{exp}/work/{doc}/`에 남는 기록 (입력 PDF·쪽 PNG·스키마는 다시 만들 수 있어 옮기지 않고, 임시 폴더는 지움):

| 파일 | 내용 |
|---|---|
| `trajectory.html` | pi 세션을 HTML로 (브라우저로 진행 과정 확인) |
| `session.jsonl` | pi 세션 원본 |
| `result.json` | 하네스 요약: ok(변환 성공), stopReason(stop · error · timeout …), 단계별 초(steps), 차례 수, 토큰·비용, guard_blocks, 응답 모델, prepare·convert 결과 |
| `pi_events_summary.jsonl` | 응답별 모델·토큰·비용·종료 이유, 도구 호출별 이름·경로·오류 여부 |
| `guard.jsonl` | 가드가 막은 호출 |
| `progress.log` | 화면에 나온 진행 줄 (도구 호출, 재시도, 고정 단계) |
| `harness_stderr.txt`, `pipeline_stderr.txt`, `mcp.log` | 하네스·고정 단계·MCP 서버 출력 |
| `ir.json`, `ir_resolved.json`, `crops/` | 에이전트가 쓴 JSON, 그림을 잘라 넣은 JSON |
| `convert_errors.txt` | 변환 실패 시 오류 (`JSON 경로: 이유`) |

## 에이전트 입력: 쪽 정보 JSON (`page_k.json`)

준비 단계가 PyMuPDF로 PDF에서 **그대로 읽은 값만** 쪽마다 JSON으로 만든다. 문단·정렬·간격·표 구조 같은 계산값은 넣지 않는다.
좌표·길이는 mm(쪽 왼쪽 위 기준), 글자 크기는 pt.

| 키 | 내용 |
|---|---|
| `size_mm`, `rotation` | 쪽 크기·회전 |
| `fonts[]` | 쪽에 쓰인 글꼴 이름·종류(Type0/Type3)·내장 여부. CP949 이름이 깨져 들어간 것은 되돌림 (`ÈÞ¸Õ¸íÁ¶` → `휴먼명조`) |
| `lines[].spans[]` | 글자 조각: `text`, `font`, `font_type`, `size`, `color`, `flags`(bold·italic·superscript·serif·mono), `bbox`, `origin`(기준선 시작점). 줄 묶음과 `block` 번호는 PyMuPDF 기준 |
| `drawings[]` | 선·면: `bbox`, `stroke`, `fill`, `width`, `dashes`, `closed`, `segments`(line·rect·quad·curve 좌표) |
| `images[]` | 그림 `bbox`, 원본 픽셀 크기, `xref` |

알려진 한계 (프롬프트에도 적음): Type3 글꼴(`T1`, `T4` …) 글자는 원래 글꼴 이름이 없고 띄어쓰기가 빠질 수 있다. 수식 글자는 `HyhwpEQ` 글꼴의 사용자 정의 문자(U+E000~)라 글자로 읽을 수 없다.
크기: dev 문서 쪽당 15~62 KB (report_0 1쪽 62 KB, exam_1 1쪽 50 KB).

## 모델용 도구: MCP (`mcp/server.py`)

| 도구 (pi 이름) | 하는 일 |
|---|---|
| `check_ir` (`mcp__hwpx__check_ir`) | 작업 폴더의 `ir.json`을 **최종 변환과 같은 코드**(그림 crop 잘라내기 → 스키마·스타일 참조 검사 → HWPX 만들기)로 임시 폴더에서 변환해 보고, 통과 또는 `줄 번호 · JSON 안 경로: 이유` 오류 목록(최대 50개)을 돌려줌. JSON 문법 오류는 그 줄 앞뒤도 보여 줌. 작업 폴더는 바꾸지 않음 |
| `compare_pdf` (`mcp__hwpx__compare_pdf`) | 렌더링 없이 `ir.json`을 입력 PDF(`page_k.json`)와 직접 비교 (정답 안 씀): 빠진·남는 글자(ir.json 줄 번호, 순서만 다른 것·쪽 번호 같은 짧은 번호·수식 글자는 뺌), charStyle 글자 크기·색이 PDF와 다른 것(3글자 이상), PDF 영문 글꼴 이름(`HCRBatang` 등)을 그대로 쓴 것, 수식 개수·크기 누락, 쪽 크기·여백, 그림·선 개수와 선 위치. 줄 나눔·쪽 넘침은 모름 |
| `render_pdf` (`mcp__hwpx__render_pdf`) | `ir.json` → HWPX → **Windows 한글**(평가와 같은 `eval/render.py` 방식)로 PDF → 입력 PDF와 비교 (정답 안 씀). 쪽 수, 글자 위치(1mm 안 비율, 어긋나기 시작하는 줄의 세로·가로 mm), 겹쳐 그린 그림 `render_diff_k.png`(빨강 = 입력에만, 파랑 = 렌더링에만). 문서마다 8번까지, 한글 하나를 켜 두고 차례로 처리, 한 번에 약 2초 (`render.py`, Windows 쪽은 `render_daemon.py`) |

- 하네스가 `createMcpExtension`(전역·프로젝트 `mcp.json`은 읽지 않음)과 `registerMcpServer("hwpx", { exposure: "direct" })`로 붙임
- 서버는 pi 가드 밖에서 돌므로 서버 코드가 지킴: 작업 폴더는 시작할 때 고정, 모델이 준 경로는 열지 않음(`path` 인자는 받되 무시하고 이름만 확인), 돌려주는 내용에 임시·저장소 경로를 넣지 않음
- 프롬프트와 도구 결과 양쪽에서 "전체를 다시 쓰지 말고 알려 준 줄만 `edit`로 고치라"고 안내 (전체를 다시 쓰다 새 문법 오류를 반복한 일이 있었음)
- 같은 도구 오류가 10번 연속이면 하네스가 실행을 끊음 (`stopReason: repeated_tool_error`). 약한 모델이 거부된 호출을 끝없이 반복한 일이 있었음

## 격리 설정 (정답·평가 코드에 접근하지 못하게)

pi 자체에는 샌드박스가 없으므로 (pi `docs/security.md`) 아래를 겹쳐 쓴다. 모두 `harness/agent.ts`와 `run.py` 코드에 있다.

| 장치 | 막는 것 |
|---|---|
| 작업 폴더를 저장소 밖 `~/.cache/pdf2hwpx_runs/{exp}/{doc}/`에 둠 (`PDF2HWPX_RUN_ROOT`로 변경), 하네스 기록은 그 옆 `{doc}.out/` | 상대 경로로 저장소·기록에 닿기 |
| `DefaultResourceLoader`: `noExtensions · noSkills · noPromptTemplates · noThemes · noContextFiles`, 시스템 프롬프트 교체, 덧붙임 없음 | 저장소 AGENTS.md·CLAUDE.md, 전역·프로젝트 확장·스킬 불러오기 (pi는 프롬프트 끝에 작업 폴더 경로만 붙임) |
| `tools`: read · write · edit (+ `mcp__hwpx__check_ir`), bash 없음 + 인라인 가드 | 명령 실행, 작업 폴더 밖 경로(절대 경로·`..`·`~`·심볼릭 링크), 허용 외 도구 |
| `SettingsManager.inMemory`, `PI_CODING_AGENT_DIR=agents/hslee/pi` | 전역 `~/.pi` 설정·인증 |
| 하네스에 넘기는 환경 변수 최소화 (PATH·HOME·LANG·TERM·`*_API_KEY`) | 다른 경로·비밀 정보 노출 |
| 프롬프트에 평가 지표·평가 방법을 쓰지 않음 | 평가에 맞춘 꼼수 |

`guard_blocks`가 0이 아니면 `work/{doc}/guard.jsonl`을 확인한다. 도구 단계에서 bash를 열 때는 이것만으로 부족하므로 OS 격리를 함께 쓴다.

## 지킬 것

- 입력은 `data/inputs/{doc}.pdf`만. 정답 HWPX, `data/gt/`, 평가 점수는 에이전트에 넘기지 않는다
