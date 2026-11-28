# hslee — pi SDK 하네스 에이전트

[pi](https://pi.dev)의 SDK(`@earendil-works/pi-coding-agent` 1.6.0)를 라이브러리로 써서 입력 PDF → 중간 산출물 JSON(스키마 v0.2) → HWPX를 만든다.
지금 단계: **LLM만** (커스텀 도구 없음, pi 기본 도구 read/write/edit만). 다음 단계에서 하네스에 도구를 붙인다.

```
run.py (Python, 실험 진입점) ─ 문서 목록 · config.json · agent_log.json
 └ node harness/agent.ts <config.json>      ← 문서마다 프로세스 하나, 아래를 고정 순서로 (LLM이 부르거나 건너뛸 수 없음)
    1. 준비      python pipeline.py prepare   저장소 밖 작업 폴더에 input.pdf · page_k.png · schema.json · example.json
    2. LLM 실행  pi SDK session.prompt()      모델·도구(read·write·edit)·가드·시스템 프롬프트를 코드로 구성 → ir.json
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
$R --exp hslee_base_1128 --provider openrouter --model anthropic/claude-sonnet-5.5 --docs resume_0   # 한 문서
$R --exp hslee_base_1128 --provider openrouter --model anthropic/claude-sonnet-5.5                   # dev 10개
```

| 옵션 | 기본값 | 내용 |
|---|---|---|
| `--provider`, `--model` | (필수) | pi의 provider와 모델 id |
| `--thinking` | `medium` | off · minimal · low · medium · high · xhigh · max |
| `--prompt` | `llm_only` | `prompts/{이름}.md` |
| `--dpi` | 300 | 에이전트에 보여 줄 쪽 이미지 DPI |
| `--timeout` | 1800 | LLM 실행 제한(초). 넘으면 세션을 중단하고 (`stopReason: timeout`) 변환은 그대로 진행 |
| `--split test` | 거부 | `--final-test`를 함께 줘야 실행 |

실행 중에는 도구 호출이 한 줄씩 보인다 (`#차례 도구 경로`, 가드 차단은 `[guard]`).
평가는 Windows cmd (`eval/`): `python run_eval.py --exp {실험} --pred ..\results\{실험}\pred --split dev`

## 파일

| 파일 | 내용 |
|---|---|
| `run.py` | 실험 러너 (문서 목록, 하네스 설정·호출, 기록 정리, `agent_log.json`) |
| `harness/agent.ts` | 문서 하나를 준비 → LLM → 변환까지 고정 순서로 실행하고 세션에 기록. 설정은 `config.json` 하나로 받음 |
| `pipeline.py` | 고정 단계의 Python 코드: `prepare`(작업 폴더·쪽 이미지·사용자 메시지), `convert`(그림 잘라내기·ir2hwpx). 결과는 JSON 한 줄 |
| `harness/package.json`, `package-lock.json` | pi SDK 버전 고정 (`node_modules/`는 커밋 안 함) |
| `extensions/sandbox_guard.ts` | `createSandboxGuard({root, allowed, onBlock})`: 작업 폴더 밖 경로·허용 외 도구 차단 |
| `prompts/llm_only.md` | 시스템 프롬프트 |
| `pi/` | pi 인증·모델 캐시 폴더 (자동 생성, 커밋 안 함) |

`results/{exp}/work/{doc}/`에 남는 기록 (입력 PDF·쪽 PNG·스키마는 다시 만들 수 있어 옮기지 않고, 임시 폴더는 지움):

| 파일 | 내용 |
|---|---|
| `trajectory.html` | pi 세션을 HTML로 (브라우저로 진행 과정 확인) |
| `session.jsonl` | pi 세션 원본 |
| `result.json` | 하네스 요약: ok(변환 성공), stopReason(stop · error · timeout …), 단계별 초(steps), 차례 수, 토큰·비용, guard_blocks, 응답 모델, prepare·convert 결과 |
| `pi_events_summary.jsonl` | 응답별 모델·토큰·비용·종료 이유, 도구 호출별 이름·경로·오류 여부 |
| `guard.jsonl` | 가드가 막은 호출 |
| `harness_stderr.txt`, `pipeline_stderr.txt` | 하네스·고정 단계 오류 출력 |
| `ir.json`, `ir_resolved.json`, `crops/` | 에이전트가 쓴 JSON, 그림을 잘라 넣은 JSON |
| `convert_errors.txt` | 변환 실패 시 오류 (`JSON 경로: 이유`) |

## 격리 설정 (정답·평가 코드에 접근하지 못하게)

pi 자체에는 샌드박스가 없으므로 (pi `docs/security.md`) 아래를 겹쳐 쓴다. 모두 `harness/agent.ts`와 `run.py` 코드에 있다.

| 장치 | 막는 것 |
|---|---|
| 작업 폴더를 저장소 밖 `~/.cache/pdf2hwpx_runs/{exp}/{doc}/`에 둠 (`PDF2HWPX_RUN_ROOT`로 변경), 하네스 기록은 그 옆 `{doc}.out/` | 상대 경로로 저장소·기록에 닿기 |
| `DefaultResourceLoader`: `noExtensions · noSkills · noPromptTemplates · noThemes · noContextFiles`, 시스템 프롬프트 교체, 덧붙임 없음 | 저장소 AGENTS.md·CLAUDE.md, 전역·프로젝트 확장·스킬 불러오기 (pi는 프롬프트 끝에 작업 폴더 경로만 붙임) |
| `tools: read · write · edit` (bash 없음) + 인라인 가드 | 명령 실행, 작업 폴더 밖 경로(절대 경로·`..`·`~`·심볼릭 링크), 허용 외 도구 |
| `SettingsManager.inMemory`, `PI_CODING_AGENT_DIR=agents/hslee/pi` | 전역 `~/.pi` 설정·인증 |
| 하네스에 넘기는 환경 변수 최소화 (PATH·HOME·LANG·TERM·`*_API_KEY`) | 다른 경로·비밀 정보 노출 |
| 프롬프트에 평가 지표·평가 방법을 쓰지 않음 | 평가에 맞춘 꼼수 |

`guard_blocks`가 0이 아니면 `work/{doc}/guard.jsonl`을 확인한다. 도구 단계에서 bash를 열 때는 이것만으로 부족하므로 OS 격리를 함께 쓴다.

## 지킬 것

- 입력은 `data/inputs/{doc}.pdf`만. 정답 HWPX, `data/gt/`, 평가 점수는 에이전트에 넘기지 않는다
