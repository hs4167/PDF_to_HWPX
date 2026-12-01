# 왕복 검증 hslee_roundtrip_v03_1130

정답 HWPX → hwpx2ir → ir2hwpx → 정답과 오프라인 비교 (한글 렌더링 없음, 실제 점수는 run_eval.py)

| 문서 | 짝/정답 요소 | 글자 오류율 | 문단 정의 같음 | 글자 정의 같음 | M4-a식 | M4-b식 | 그릇 같음 | 손실 건수 |
|---|---|---|---|---|---|---|---|---|
| exam_1 | 75/75 | 0.0 | 0.0 | 0.0952 | 0.0 | 1.0 | 1.0 | 188 |
| exam_5 | 118/118 | 0.0 | 0.1538 | 0.0462 | 0.0 | 1.0 | 1.0 | 44 |
| paper_0 | 17/17 | 0.0 | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 | 0 |
| paper_5 | 33/33 | 0.001 | 0.0 | 0.0 | 0.0 | 1.0 | 1.0 | 6 |
| legal_0 | 110/110 | 0.0 | 0.0 | 0.0 | 0.0 | 1.0 | 1.0 | 28 |
| legal_5 | 64/64 | 0.0 | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 | 26 |
| resume_0 | 78/78 | 0.0 | 0.0 | 0.9643 | 0.0 | 1.0 | 1.0 | 29 |
| resume_5 | 150/150 | 0.0 | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 | 1 |
| report_0 | 140/140 | 0.0 | 0.0 | 0.0 | 0.0 | 1.0 | 1.0 | 35 |
| report_5 | 9/9 | 0.1556 | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 | 5 |

## 손실 (스키마로 표현하지 못한 것, 전체 합)

| 건수 | 내용 |
|---|---|
| 108 | 문단 테두리·배경 |
| 62 | 글자 모양: offset |
| 37 | 문단 모양: snapToGrid=0 |
| 34 | 배치: 정렬 기준(가운데·오른쪽 등)을 오프셋으로 바꿈 |
| 18 | 표: 기본 칸 여백(inMargin) 다름 |
| 16 | 배치: 세로 문단·가로 종이 기준 (단 기준으로 바꿈) |
| 16 | 선: 문단 기준 위치 (종이 기준으로 근사) |
| 11 | 배치: 가로 기준 문단 (단 기준으로 바꿈) |
| 9 | 글자 모양: 언어별 ratio 다름 |
| 9 | 글자 모양: useKerning=1 |
| 7 | 컨트롤 fieldBegin |
| 7 | 컨트롤 fieldEnd |
| 6 | 탭: 자동 탭 |
| 5 | 문단 모양: condense=20 |
| 4 | 쪽 번호 자동 번호(글자 안) |
| 3 | 문단 모양: condense=25 |
| 3 | 문단 모양: condense=75 |
| 1 | 구역(section XML) 2개 → 하나로 합침 |
| 1 | 배치: 세로 기준 쪽(종이 기준으로 바꿈) |
| 1 | 글자 모양: 언어별 spacing 다름 |
| 1 | 컨트롤 pageHiding |
| 1 | 문단 모양: 세로 정렬 |
| 1 | 탭 채움 CIRCLE |
| 1 | 묶음 개체를 풂 (묶음 정보 없음) |

## 문단 모양 정의에서 자주 다른 속성 (짝 수)

| 짝 수 | 속성 |
|---|---|
| 316 | `paraPr@textDir` |
| 93 | `paraPr@snapToGrid` |
| 18 | `paraPr@condense` |
| 18 | `paraPr/border@connect` |
| 2 | `paraPr/border@ignoreMargin` |
| 2 | `paraPr/border@offsetBottom` |
| 2 | `paraPr/border@offsetLeft` |
| 2 | `paraPr/border@offsetRight` |
| 2 | `paraPr/border@offsetTop` |
| 1 | `paraPr/align@vertical` |

## 글자 모양 정의에서 자주 다른 속성 (짝 수)

| 짝 수 | 속성 |
|---|---|
| 223 | `charPr/shadow@color` |
| 17 | `charPr/strikeout@color` |
| 16 | `charPr@useKerning` |
| 4 | `charPr/offset@hangul` |
| 4 | `charPr/offset@hanja` |
| 4 | `charPr/offset@japanese` |
| 4 | `charPr/offset@latin` |
| 4 | `charPr/offset@other` |
| 4 | `charPr/offset@symbol` |
| 4 | `charPr/offset@user` |
| 2 | `charPr/ratio@latin` |
| 2 | `charPr@textColor` |
| 1 | `charPr/underline@color` |
