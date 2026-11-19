# agents

에이전트 구현 폴더. 각자 `agents/{이름}/` 안에서만 작업합니다.

```
agents/
├─ hslee/
│   ├─ README.md     실행 방법, 사용 모델·도구
│   └─ ...
└─ {이름}/
```

## 규칙

- 입력: `data/inputs/{문서}.pdf`만 읽습니다 (정답 HWPX, `data/gt/`, 평가 점수 사용 금지)
- 출력: `results/{실험 이름}/pred/{문서}.hwpx`
- 공용 코드(`eval/`, `tools/`)는 import해서 쓰고 수정하지 않습니다. 고칠 일이 있으면 이슈로 논의
- 추가 패키지는 각자 폴더의 `requirements.txt`에 적습니다
- API 키는 저장소 맨 위 `.env`에 둡니다

## 평가

```bat
cd eval
python run_eval.py --exp {실험 이름} --pred ..\results\{실험 이름}\pred --split dev
```
