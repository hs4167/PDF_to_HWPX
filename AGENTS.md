# 작업 규칙

사람과 AI 코딩 도구(Codex, Claude Code 등)가 함께 따르는 규칙입니다. 처음 오셨다면 README로 환경부터 준비하세요.

## 1. 개발

- 에이전트는 `agents/{이름}/` 안에서만 만듭니다 (`agents/README.md` 참고)
- 에이전트 실행 중 읽을 수 있는 데이터는 `data/inputs/{문서}.pdf`뿐입니다
  - 금지: `data/` 아래 유형별 폴더(정답 HWPX), `data/gt/`, `results/*/docs/`, 평가 점수
  - 자기 피드백은 "예측 HWPX → PDF → 입력 PDF와 비교"처럼 정답 없이 얻는 신호만 씁니다
- `eval/`, `tools/`, `data/split.json`은 수정하지 않습니다. 고칠 일이 있으면 이슈로 먼저 논의합니다
- 평가용(test) 41개는 최종 평가에서 한 번만 씁니다. 개발 중에는 `--split dev`만 씁니다
- 추가 패키지는 `agents/{이름}/requirements.txt`에, API 키는 저장소 맨 위 `.env`에 둡니다
- 한글 자동화 코드는 Windows(conda 환경 `pdf_to_hwpx`)에서만 돌아갑니다. WSL·리눅스에서는 실행하지 않습니다

## 2. 브랜치와 커밋

- 브랜치: `{이름}/{주제}` (예: `hslee/baseline`). `main`에 직접 push하지 않고 PR로 합칩니다
- 커밋 메시지: `타입: 한글 요약` (Conventional Commits)

| 타입 | 언제 | 예 |
|---|---|---|
| `feat` | 기능 추가 | `feat: 표 칸 병합 인식 추가` |
| `fix` | 버그 수정 | `fix: 2단 문서 읽기 순서 오류 수정` |
| `refactor` | 동작은 같고 구조만 변경 | `refactor: 프롬프트 생성 함수 분리` |
| `docs` | 문서만 변경 | `docs: README 설치 순서 수정` |
| `exp` | 실험 결과 추가 | `exp: hslee_baseline_1120 결과 추가` |
| `chore` | 설정·폴더 등 기타 | `chore: .gitignore에 캐시 폴더 추가` |

- 한 커밋에는 한 가지 변경만 담습니다. 코드 변경과 실험 결과는 따로 커밋합니다
- 커밋하지 않는 것: `data/`의 정답·입력 파일, `*.dll`, `.env`, `results/*/pred/`, `results/*/work/` (`.gitignore`에 있음). `git add` 전에 `git status`로 확인합니다

## 3. 실험 기록

한 번의 실험 = `results/` 폴더 하나 = GitHub 커밋 하나 = 노션 행 하나

1. **실험 이름 정하기**: `{이름}_{방법}_{월일}` (예: `hslee_baseline_1120`)
2. **코드 커밋**: 실험할 코드를 먼저 커밋하고 해시를 적어 둡니다
   ```bash
   git log -1 --format=%h
   ```
3. **예측 만들기**: 에이전트 출력을 `results/{실험 이름}/pred/{문서}.hwpx`에 저장
4. **평가** (`eval/` 폴더에서)
   ```bat
   python run_eval.py --exp {실험 이름} --pred ..\results\{실험 이름}\pred --split dev
   ```
5. **결과 커밋**: `scores.csv`, `summary.json`, `meta.json` 3개만
   ```bash
   git add results/{실험 이름}/scores.csv results/{실험 이름}/summary.json results/{실험 이름}/meta.json
   git commit -m "exp: {실험 이름} 결과 추가"
   git push
   ```
6. **노션 기록**: 실험 결과 데이터베이스에 한 행 추가 (링크: **(공유된 노션 링크)**)

| 노션 열 | 어디서 |
|---|---|
| 실험 이름 | 1의 이름 (`results/` 폴더 이름과 같게) |
| 작성자, 방법, 모델 | 직접 입력. 방법은 이전 실험과 무엇이 다른지 한 줄 |
| 날짜 | `meta.json`의 `evaluated_at` |
| 분할 | `meta.json`의 `split` |
| 커밋 | 2의 해시 (코드 커밋, 결과 커밋 아님) |
| M0 통과율 | `summary.json`의 `M0_pass_rate` |
| M1~M7, Overall | `summary.json`의 `mean`, 소수 셋째 자리 |
| 문서당 시간·비용 | 에이전트 실행 기록 |
| 상태 | 진행 중 / 완료 / 폐기 |
| 관찰 | 잘된 점·실패 원인 한 줄. 자세한 내용과 유형별 점수(`summary.json`의 `by_type`)는 행 페이지 본문에 |

- 점수가 나빠도 지우지 않고 상태를 `폐기`로 남깁니다
- 어디서 감점됐는지는 `results/{실험 이름}/docs/{문서}.json`에서 확인합니다 (커밋하지 않음)
