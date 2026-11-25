# hslee — pi harness 에이전트

[pi](https://pi.dev) (`@earendil-works/pi-coding-agent`)로 입력 PDF → 중간 산출물 JSON(스키마 v0.2) → HWPX를 만든다.
지금 단계: **LLM만** (커스텀 도구 없음, pi 기본 도구 read/write/edit만). 다음 단계에서 `extensions/`에 도구를 붙인다.

## 설치 (WSL)

```bash
npm install -g --ignore-scripts @earendil-works/pi-coding-agent   # Node 22.19 이상
pi --version
uv run --with-requirements agents/hslee/requirements.txt python -c "import pymupdf"   # 파이썬 패키지 확인
```

저장소 맨 위 `.env` (커밋 안 됨):

```
ANTHROPIC_API_KEY=...
OPENROUTER_API_KEY=...
```

pi 설정 폴더는 전역 `~/.pi` 대신 `agents/hslee/pi/`를 쓴다 (`PI_CODING_AGENT_DIR`, 러너가 지정). 모델 이름 확인:

```bash
PI_CODING_AGENT_DIR=agents/hslee/pi pi --list-models sonnet
```

## 실행 (저장소 맨 위에서)

```bash
# 1) 작업 폴더·명령만 확인
uv run --with-requirements agents/hslee/requirements.txt agents/hslee/run.py --exp tmp_dry --docs resume_0 --dry-run
# 2) 한 문서
uv run --with-requirements agents/hslee/requirements.txt agents/hslee/run.py --exp hslee_llmonly_1125 --provider anthropic --model {모델} --docs resume_0
# 3) dev 10개
uv run --with-requirements agents/hslee/requirements.txt agents/hslee/run.py --exp hslee_llmonly_1125 --provider openrouter --model {모델}
```

평가는 Windows cmd (`eval/`): `python run_eval.py --exp hslee_llmonly_1125 --pred ..\results\hslee_llmonly_1125\pred --split dev`

## 동작

1. 저장소 밖 작업 폴더에 `input.pdf`, `page_k.png`(기본 150 DPI), `schema.json`, `example.json`만 둔다
2. 그 폴더를 cwd로 `pi -p --mode json --session-dir {작업 폴더 옆} -nc -ne -e extensions/sandbox_guard.ts --no-mcp -na --tools read,write,edit --system-prompt prompts/{prompt}.md`
3. 에이전트가 쓴 `ir.json`의 그림 `crop:p{쪽}:{x},{y},{w},{h}`(mm)를 PDF에서 잘라 `ir_resolved.json` → `mapping/ir2hwpx.py`의 `convert()` → `results/{exp}/pred/{doc}.hwpx`
4. `results/{exp}/agent_log.json`: 코드 해시, 모델, 문서별 시간·토큰·비용·성공 여부 (노션 "문서당 시간·비용")

| 파일 | 내용 |
|---|---|
| `run.py` | 러너 (`--split test`는 `--final-test` 없으면 거부) |
| `prompts/llm_only.md` | 시스템 프롬프트 (`--prompt` 로 다른 파일 선택) |
| `pi/settings.json` | pi 기본 설정 (thinking 기본값) |
| `extensions/sandbox_guard.ts` | 작업 폴더 밖 접근·허용 외 도구 차단 |

`results/{exp}/work/{doc}/`에 남는 기록 (입력 PDF·쪽 PNG·스키마는 다시 만들 수 있어 옮기지 않고, 임시 작업 폴더는 지움): `trajectory.html`(pi 세션을 HTML로, 브라우저로 열어 진행 과정 확인), `session.jsonl`(pi 세션 원본), `pi_events_summary.jsonl`(응답별 모델·토큰·비용, 도구 호출 성공 여부), `pi_stderr.txt`, `ir.json`, `convert_errors.txt`(실패 시).

## 격리 설정 (정답·평가 코드에 접근하지 못하게)

pi 자체에는 샌드박스가 없으므로 (pi `docs/security.md`) 아래를 겹쳐 쓴다.

| 장치 | 막는 것 |
|---|---|
| 작업 폴더를 저장소 밖 `~/.cache/pdf2hwpx_runs/{exp}/{doc}/`에 둠 (`PDF2HWPX_RUN_ROOT`로 변경) | 상대 경로로 저장소에 닿기, 상위 폴더의 AGENTS.md 발견. 끝나면 `results/{exp}/work/{doc}/`로 복사 |
| `extensions/sandbox_guard.ts` (`-ne -e`로 이것만 불러옴) | 허용 도구(read·write·edit) 외 호출, 작업 폴더 밖 경로(절대 경로·`..`·`~`·심볼릭 링크). 막힌 횟수는 `agent_log.json`의 `guard_blocks` |
| `--tools read,write,edit` (bash 없음) | 명령 실행으로 가드 우회 |
| `-nc -na --no-mcp --no-session`, `PI_CODING_AGENT_DIR=agents/hslee/pi` | 저장소 지침 파일·프로젝트 설정·MCP·전역 확장 불러오기 |
| pi에 넘기는 환경 변수 최소화 (PATH·HOME·LANG·TERM·`*_API_KEY`) | 다른 경로·비밀 정보 노출 |
| 프롬프트에 평가 지표·평가 방법을 쓰지 않음 | 평가에 맞춘 꼼수 |

`guard_blocks`가 0이 아니면 `work/{doc}/pi_stderr.txt`의 `[guard]` 줄을 확인한다.
도구 단계에서 bash를 열 때는 이것만으로 부족하므로 bubblewrap(`sudo apt install bubblewrap`) 등으로 작업 폴더만 보이게 프로세스를 가둔다.

## 지킬 것

- 입력은 `data/inputs/{doc}.pdf`만. 정답 HWPX, `data/gt/`, 평가 점수는 에이전트에 넘기지 않는다
