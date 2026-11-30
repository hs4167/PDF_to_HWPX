# mapping

중간 산출물(JSON) → HWPX 매핑 도구

```
mapping/
├─ ir2hwpx.py                  매핑 도구
├─ hwpx2ir.py                  역변환 (정답 HWPX → JSON, 왕복 검증용, 스키마로 못 쓰는 것은 손실 목록)
├─ roundtrip.py                왕복 검증 (dev 정답 → hwpx2ir → ir2hwpx → 오프라인 비교, results/{exp}/roundtrip.md)
├─ schema/ir_v0.3.schema.json  JSON 스키마 (v0.3, 매핑 도구가 씀. 0.2 문서도 통과)
├─ schema/example_v0.3.json    예시 (v0.3 항목 포함, crops/에 예시 그림)
├─ schema/ir_v0.2.schema.json  이전 스키마 (이전 실험 재현용)
└─ template/blank.hwpx         빈 한글 문서 (header 기본 정의·구역 설정의 바탕)
```

## 사용법

```bash
python mapping/ir2hwpx.py 입력.json 출력.hwpx            # 변환
python mapping/ir2hwpx.py 입력.json --check              # 검사만
python mapping/ir2hwpx.py 입력.json 출력.hwpx --images 그림폴더
```

- 오류는 `JSON 안 경로: 이유` 형식으로 모두 출력하고 종료 코드 1 (에이전트가 읽고 고칠 수 있게)
- 검사: 스키마(jsonschema) + 정의되지 않은 스타일 id 참조
- 파이썬에서: `from ir2hwpx import convert; errs = convert(json_path, out_path)`

## 동작 요약 (근거: `docs/hwpx xml rule.md`)

| JSON | HWPX |
|---|---|
| `styles.char/para/cell/shape/lists` | header의 charPr / paraPr / borderFill / numbering·bullet을 빈 문서 정의 뒤에 추가 |
| `styles.para[].name` + `charStyle` | 이름 있는 문단 스타일(hh:style). 한글 기본 이름(본문, 개요 1, 캡션 등)이면 그 스타일 정의를 바꿔 씀. 이름이 없으면 바탕글, 개요 문단은 "개요 n", 캡션은 "캡션" |
| `page`, `sections[].columns` | 첫 문단의 secPr(용지·여백), colPr(단·구분선) |
| 문단 `items` | 같은 글자 모양이 이어지면 한 run, 탭·줄바꿈·고정폭 빈칸은 `hp:t` 안 요소, 형광펜은 markpen |
| 표 | 칸 주소·병합 계산, 열 너비·행 높이를 칸마다 펼침, 맞닿은 변은 양쪽 칸에 같은 값 |
| 그림 | BinData(무압축) + content.hpf 등록, orgSz = 보이는 크기 |
| 고정 개체 (`placement.mode = fixed`) | 종이(PAPER) 기준 x, y |
| 머리말·꼬리말·쪽 번호 | 시작 쪽 첫 문단의 run 안 컨트롤 |
| 줄 배치 | 모두 비워 둠 (`<hp:linesegarray/>`) → 한글이 다시 계산 |
| `obs` | 쓰지 않음 |
| (v0.3) 수식 `width`·`height`·`baseline` | `hp:sz`, `baseLine` (없으면 대략값·85) |
| (v0.3) 글자 `fonts` | 언어별 `fontRef` (없는 언어는 `font`) |
| (v0.3) `shape`·`textbox`의 `kind: polygon` + `points` | `hp:polygon` + `hc:pt` (감싸는 상자 기준, 닫는 점 추가), 종이 기준 고정 |
| (v0.3) `textbox`의 `kind: ellipse` | `hp:ellipse` + `drawText` |
| (v0.3) `round` | `hp:rect@ratio` |
| (v0.3) `shapeStyle.line`의 `head`·`tail`·`headSize`·`tailSize`·`cap` | `lineShape@headStyle·tailStyle·headSz·tailSz·endCap` |
| (v0.3) `startNumbers` | `secPr/startNum@page`, `footNotePr·endNotePr/numbering@newNum`, 각주 `autoNum@num` |
| 채우기 없는 도형·글상자 | `winBrush alpha=255` (투명). 2026-11-30 전에는 글상자를 흰색 불투명으로 만들었음 |

## 아직 한글로 확인하지 않은 것

- 만든 파일이 한글에서 열리는지 (정의 번호 순서, 부가 파일을 빈 문서 그대로 둔 것 포함)
- 수식 크기(`hp:sz`)를 대략값으로 넣어도 한글이 다시 계산하는지
- 행 높이를 생략했을 때 기본 높이(약 6.6mm)에서 내용에 맞게 늘어나는지
- 표·수식·글상자가 있는 문서에서 줄 배치를 비워도 되는지
- 단 개수가 바뀌는 두 번째 section 처리
