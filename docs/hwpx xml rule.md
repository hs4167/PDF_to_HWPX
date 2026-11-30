# hwpx xml rule

빈 한글 문서(header.xml, section0.xml)를 기준으로 파악한 HWPX(OWPML) XML 규칙 정리.
파일에서 **직접 확인한 것**과 **추정·미확인**을 구분해서 기록한다.

- 최초 작성: 2026-10-27
- 기준 파일: 아무것도 작성하지 않은 빈 한글 문서 (A4 세로, 기본 서식)

---

## 0. 배경 지식

### 0.1 한글 파일 형식 세 가지
| 이름 | 종류 | 확장자 | 특징 |
|---|---|---|---|
| HWP | 바이너리 | `.hwp` | 사람이 읽을 수 없음. 이 문서의 규칙은 **적용 안 됨** |
| HWPML | XML | `.hml` | XML 파일 1개로 된 예전 형식 |
| OWPML | 개방형 XML | `.hwpx` (한글 2010~), `.owpml` (한글 2018~) | ZIP 안에 XML 여러 개. **이 문서의 대상** |

- .hwp 파일은 한글에서 **.hwpx로 다른 이름으로 저장**하면 같은 방식으로 분석 가능
- 한컴이 2010년에 HWP·HWPML 규격을, 이후 OWPML(KS X 6101)을 공개

### 0.2 header.xml과 section0.xml의 역할
| 파일 | 역할 | 비유 |
|---|---|---|
| header.xml | 글꼴, 글자 모양, 문단 모양, 스타일 **정의** | 사전 |
| section0.xml | 실제 글·도형 + 어떤 정의를 쓸지 **번호로 참조** | 사전 번호를 찍은 본문 |

- 스타일(바탕글, 본문, 개요 1 …)의 세부 정의도 **모두 header.xml 안**에 있음. section0.xml은 `styleIDRef` 번호만 적음

### 0.3 id / IDRef (참조 방식)
- 정의하는 쪽은 `id`, 가져다 쓰는 쪽은 **`대상이름 + IDRef`** (예: `charPrIDRef` → `hh:charPr`)
- HTML의 class처럼 **하나의 정의를 여러 곳에서 공유**
- id 번호는 **목록마다 따로** 매김 (`charPr id=0`, `paraPr id=0`, `style id=0`이 동시에 존재)
- 예외: 글꼴은 `fontRef hangul="1"` 처럼 언어별 속성으로 참조
- `hp:p id`, 도형 `id`/`instid`는 참조용이 아니라 **개체 자체의 고유 번호**

| 참조 속성 | 가리키는 정의 |
|---|---|
| `charPrIDRef` | `hh:charPr` |
| `paraPrIDRef` | `hh:paraPr` |
| `styleIDRef`, `nextStyleIDRef` | `hh:style` |
| `borderFillIDRef` | `hh:borderFill` |
| `tabPrIDRef` | `hh:tabPr` |
| `outlineShapeIDRef` | `hh:numbering` |

### 0.4 XML 주석
- `<!-- 내용 -->`, 여러 줄 가능
- 주석 안에 `--` 금지, 태그 속성 사이에는 못 넣음, `<?xml ?>` 선언보다 앞에 못 넣음, 중첩 불가
- 한글에서 저장하면 주석은 **사라짐** → 공부용 정리본에만 쓰고, 다시 hwpx로 묶을 파일에는 넣지 않는 것을 권장

### 0.5 HWPX 파일 묶기 (ZIP 규칙)

HWPX는 ZIP 파일이지만, **아무렇게나 압축하면 한글이 열지 못한다.** XML을 고친 뒤 다시 묶을 때 아래 세 가지를 지켜야 한다.

| 규칙 | 올바른 형식 | 잘못된 예 |
|---|---|---|
| 1. 폴더째 압축하지 않기 | ZIP 맨 위에 `mimetype`, `Contents/…`가 바로 있음 | `Test_Add_Line/mimetype`, `Test_Add_Line/Contents/…` |
| 2. `mimetype`을 맨 처음에 | ZIP 안 첫 번째 파일이 `mimetype` | `mimetype`이 중간이나 끝에 있음 |
| 3. `mimetype`은 압축 안 함 | 저장 방식 `stored` (무압축) | `deflate`로 압축됨 |

- 한글이 만든 원본 파일에서 확인한 순서 (확인)
  ```
  mimetype (stored) → version.xml → Contents/header.xml → Contents/section0.xml
  → Preview/PrvText.txt → settings.xml → Preview/PrvImage.png (stored)
  → META-INF/container.rdf → Contents/content.hpf → META-INF/container.xml → META-INF/manifest.xml
  ```
  - `mimetype` 내용: `application/hwp+zip` (19바이트)
  - `Preview/PrvImage.png`도 무압축으로 저장됨 (PNG는 이미 압축된 형식이라 그런 것으로 추정)
- **Windows 탐색기의 "압축(ZIP) 폴더로 보내기"는 쓰지 않는다.** 파일 순서와 압축 방식을 고를 수 없고, 폴더를 선택하면 폴더째 압축된다
- 2026-11-07 실험: 위 세 규칙을 모두 어긴 파일(폴더째 압축, `mimetype` 10번째, 압축됨)은 한글에서 **열리지 않음** (확인). 같은 XML을 규칙대로 다시 묶은 파일과 비교해, 세 규칙 중 무엇이 결정적인지는 미확인
- 다시 묶는 방법
  - 권장: `pack_hwpx.py` 사용 → `python pack_hwpx.py <압축 푼 폴더> <생성할 파일명.hwpx>`
  - 7-Zip: 압축 푼 폴더 **안에서** 실행
    ```bat
    7z a -tzip -mx=0 ..\결과.hwpx mimetype
    7z a -tzip -mx=9 ..\결과.hwpx * -x!mimetype
    ```
- 확인 방법: `zipinfo 결과.hwpx` (또는 Python `zipfile`)로 첫 줄이 `mimetype`이고 `stor`인지 본다

---

## 1. 공통 규칙

- 첫 줄: `<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>`
- header.xml, section0.xml 모두 루트에 **같은 네임스페이스 15개**를 선언 (쓰지 않아도 전부 선언)
- 접두어 역할

| 접두어 | 담당 |
|---|---|
| `hh:` | head – 서식 정의 (header.xml) |
| `hs:` | section – 구역 (section0.xml 루트) |
| `hp:` | paragraph – 문단, 글자, 표, 그림 |
| `hc:` | core – 공통 부품 (여백 값, 채우기 등) |

---

## 2. header.xml

### 2.1 루트
- `<hh:head version="1.5" secCnt="1">`
- `secCnt` = section 파일 개수 (빈 문서는 section0 하나)

### 2.2 refList 안의 순서 (고정)
```
fontfaces → borderFills → charProperties → tabProperties
→ numberings → paraProperties → styles
```
refList 뒤에는 `compatibleDocument → docOption → metaTag → trackchageConfig`

### 2.3 개수와 id
- 각 목록의 `itemCnt` = 실제 자식 개수 (charPr 7, tabPr 3, paraPr 20, style 23 …)
- id는 0부터 순서대로. **예외: borderFill은 1부터**, numbering도 1부터
- fontface는 `fontCnt`로 글꼴 개수를 따로 표시

### 2.4 글꼴 (fontfaces)
- 언어 7종 `HANGUL, LATIN, HANJA, JAPANESE, OTHER, SYMBOL, USER` 마다 글꼴 목록을 **각각** 가짐
- 빈 문서는 7개 언어 모두 `id 0 = 함초롬돋움`, `id 1 = 함초롬바탕`

### 2.5 테두리/배경 (borderFills)
- id 1: 테두리 없음, 채우기 없음 → 쪽 테두리(pageBorderFill)가 참조
- id 2: id 1 + `hc:fillBrush`(투명) → 모든 charPr, paraPr의 border가 참조

### 2.6 글자 모양 (charPr)
- `height` = **글자 크기(pt) × 100** (1000 = 10pt)
- 자식 순서 고정: `fontRef → ratio → spacing → relSz → offset → underline → strikeout → outline → shadow`
- `fontRef`, `ratio`, `spacing`, `relSz`, `offset`은 **7개 언어별로** 값을 지정
- `fontRef hangul="1"` = HANGUL fontface의 id 1번 글꼴

| charPr id | 크기 | 글꼴 | 특이점 | 쓰는 스타일 |
|---|---|---|---|---|
| 0 | 10pt | 바탕 | | 바탕글·본문·개요1~10·캡션·줄 번호 |
| 1 | 10pt | 돋움 | | 쪽 번호 |
| 2 | 9pt | 돋움 | | 머리말 |
| 3 | 9pt | 바탕 | | 각주·미주 |
| 4 | 9pt | 돋움 | 자간 −5 | 메모 |
| 5 | 16pt | 돋움 | 색 #2E74B5 | 차례 제목 |
| 6 | 11pt | 돋움 | | 차례 1~3 |

### 2.7 탭 (tabPr)
- id 0: 자동 탭 없음 / id 1: 왼쪽 자동 탭 / id 2: 오른쪽 자동 탭

### 2.8 개요 번호 (numberings)
- 수준 1~10의 `paraHead`
- 텍스트 `^1.` `^2.` 에서 `^n` = **n수준 번호가 들어갈 자리**
- 형식: 1수준 `1.` → 2수준 `가.` → 3수준 `1)` → 4수준 `가)` → 5수준 `(1)` → 6수준 `(가)` → 7수준 ①…
- `charPrIDRef="4294967295"` = 0xFFFFFFFF = **지정 안 함**

### 2.9 문단 모양 (paraPr)
- 자식 순서: `align → heading → breakSetting → autoSpacing → switch(margin + lineSpacing) → border`
- `lineSpacing type="PERCENT" value="160"` = 줄간격 160%
- `hp:switch` 안의 `hp:case`와 `hp:default`에 여백이 두 번 적히며, **case 값 = default 값의 정확히 절반** (예: 1500 / 3000). **case가 실제 HWPUNIT** (2026-11-24 확인: 개요 문단 왼쪽 여백 case 1000/2000/3000 = 줄 배치 `horzpos` 1000/2000/3000, 줄간격 고정 20pt = case 2000). 매핑 도구는 case에 실제 값, default에 2배 값을 씀
- 개요 1~7 문단(paraPr id 2~8)은 왼쪽 여백이 단계마다 2000씩 증가 (default 기준)
- paraPr id 16~18(개요 8~10)은 `heading`도 switch로 감쌈 (2016 paragraph 네임스페이스)
- **새 서식은 목록 끝에 추가된다**: 기존에 없는 문단 모양을 쓰면 한글이 다음 번호(id 20)로 paraPr를 추가하고 `itemCnt`를 1 올림 (글상자 예시: 20 → 21). 기존 id는 그대로 유지
- 기본 문단 모양에서 달라진 값만 바뀌고 나머지 자식 구조는 동일 (id 20 = id 0에서 `align CENTER`, `breakNonLatinWord BREAK_WORD`만 다름)

### 2.10 스타일 (styles)
- 스타일 = **문단 모양 + 글자 모양 묶음**: `paraPrIDRef` + `charPrIDRef`
- `type="PARA"` 문단 스타일 / `type="CHAR"` 글자 스타일
- `langID="1042"` = 한국어
- 스타일 id와 paraPr id가 항상 같지 않음 (개요 8→paraPr 18, 개요 9→16, 개요 10→17)

---

## 3. section0.xml

### 3.1 기본 구조
```
hs:sec
└─ hp:p (문단, 여러 개 가능)
   ├─ hp:run (charPrIDRef)
   │   └─ hp:t (글자)
   └─ hp:linesegarray > hp:lineseg (줄 배치)
```

### 3.1.1 문단 구분과 줄바꿈
| 동작 | XML | 확인 |
|---|---|---|
| Enter | 새 `<hp:p>` 생성 (문단 모양은 문단 단위로 적용) | 확인 |
| 자동 줄바꿈 | 같은 `hp:p` 안에서 `lineseg`만 늘어남 | 확인 (글상자) |
| Shift + Enter | 같은 `hp:t` 안에 `<hp:lineBreak/>` | 확인 |
| Ctrl + Enter | 새 `hp:p`에 `pageBreak="1"` | 확인 (3.8) |

```xml
<hp:t>Shift + Enter는<hp:lineBreak/>하나의 문단으로 인식할 것입니다.</hp:t>
```
- `hp:t` 안에 **글자와 요소가 섞여 들어갈 수 있음** (혼합 내용). 탭 `<hp:tab/>`도 같은 방식으로 예상
- 그래서 `hp:t` 안에는 들여쓰기 공백을 넣으면 안 됨 (xml_pretty.py는 hp:t 안을 건드리지 않음)

#### Enter vs Shift+Enter 비교 결과
- Shift+Enter 문단: `hp:p` 1개, lineseg 2개 (`textpos` 0, **31**)
- Enter로 생긴 문단: 각각 새 `hp:p`, lineseg 1개씩, `textpos`는 문단마다 0부터 다시 시작
- 두 번째 문단부터는 **secPr 없이** `run > t`만 있음 (구역 설정은 첫 문단에만)
- 두 번째 문단부터 `hp:p id="0"` → **문단 id는 고유하지 않아도 됨** (첫 문단만 큰 번호)
- `vertpos`는 문단이 바뀌어도 **이어서 증가** (0 → 1600 → 3200 → 4800) → 문단 안이 아니라 **구역(본문 영역) 맨 위 기준** 위치
  - 글상자 안 문단은 글상자 안쪽 맨 위 기준으로 0부터 시작

#### textpos = 31의 의미 (확인, 2026-11-07 자동 줄바꿈 실험으로 재확인)
- "Shift + Enter는" = 14글자인데 다음 줄 시작이 31
- **구역 설정(secPr) 8 + 단 설정(colPr) 8 + 글자 14 + 줄바꿈 1 = 31**
- 즉 textpos는 화면 글자 수가 아니라, **컨트롤(secPr, colPr 등)은 8칸, `lineBreak`는 1칸**으로 세는 내부 위치 (hwp 바이너리 형식의 글자 단위와 같은 방식)
- 첫 문단에서 textpos를 계산할 때는 secPr·colPr의 16칸을 더해야 함
- 재확인: 첫 문단 자동 줄바꿈에서 둘째 줄 `textpos="67"` = 16 + 글자 51개 → 화면에서도 정확히 51번째 글자 다음("문 폭을…")에서 둘째 줄 시작 (3.7 참고)

### 3.2 문단(hp:p) 속성
- `paraPrIDRef`, `styleIDRef`, `pageBreak`, `columnBreak`, `merged`
- 빈 문서의 `id="3121190098"` (임의 번호로 보임)

### 3.3 첫 문단 규칙
- **첫 문단의 첫 run** 안에 `hp:secPr`(구역 설정)와 `hp:ctrl > hp:colPr`(단 설정)
- 실제 글자는 **그다음 run**에 들어감 (빈 문서는 `<hp:t/>`)

### 3.4 secPr 자식 순서
`grid → startNum → visibility → lineNumberShape → pagePr(margin) → footNotePr → endNotePr → pageBorderFill ×3 (BOTH, EVEN, ODD)`

### 3.5 단위 (HWPUNIT)
1pt = 100, 1mm ≈ 283.46 으로 모두 딱 맞음

| 값 | 환산 | 위치 |
|---|---|---|
| 59528 × 84186 | A4 210 × 297mm | pagePr width/height |
| 8504 | 30mm | 좌우 여백 |
| 5668 | 20mm | 위 여백 |
| 4252 | 15mm | 아래·머리말·꼬리말 |
| 1134 | 4mm | 단 간격 spaceColumns |
| 1417 | 5mm | 쪽 테두리 offset |
| 8000 | 약 28.2mm | 기본 탭 간격 tabStop |

### 3.6 줄 배치 (lineseg) 계산
- `horzsize` = 용지 폭 − 좌우 여백 = 59528 − 8504 − 8504 = **42520** ✓
- `vertsize`, `textheight` = 글자 크기 = 1000
- `baseline` = 글자 크기의 85% = 850
- `spacing` = 글자 크기 × (줄간격 − 100%) = 1000 × 0.6 = 600

### 3.7 줄 배치 재계산 실험 (2026-11-07)

**질문**: XML에서 글자를 바꾸면 한글이 lineseg를 다시 계산하는가?

기준 파일: 한 줄짜리 문단 2개 (1번 `vertpos=0`, 2번 `vertpos=1600`). 1번 문단에 본문 폭을 넘는 긴 문장을 추가해 두 줄이 되게 한 뒤, linesegarray 처리만 다르게 함. 파일은 모두 같은 스크립트로 만들고 `pack_hwpx.py` 방식으로 묶음

| 파일 | 1번 문단 linesegarray | 2번 문단 linesegarray | 열림 | 화면 |
|---|---|---|---|---|
| A | 옛날 값 그대로 (1줄) | 옛날 값 그대로 | ○ | **1번 문단 글자가 첫 줄에 모두 겹침** |
| B | 태그 삭제 | 옛날 값 (`vertpos=1600`) | ○ | 정상 (두 줄, 2번 문단 밀림) |
| C | 태그 삭제 | 태그 삭제 | ○ | 정상 |
| D | 빈 태그 `<hp:linesegarray/>` | 옛날 값 (`vertpos=1600`) | ○ | 정상 |
| D2 | 빈 태그 | 빈 태그 | ○ | 정상 |

**D, D2를 한글에서 다른 이름으로 저장한 결과** (두 파일의 section0.xml이 완전히 같음)

| 문단 | 저장된 lineseg |
|---|---|
| 1번 | `textpos=0, vertpos=0` / `textpos=67, vertpos=1600` (2줄) |
| 2번 | `textpos=0, vertpos=3200` (옛날 값 1600에서 바뀜) |

**결론** (확인)
- 모든 문단에 lineseg 값이 있으면 한글은 **틀린 값이어도 그대로 사용**한다 (A)
- linesegarray를 **비우거나(`<hp:linesegarray/>`) 태그째 지워도 파일은 열리고**, 한글이 줄 배치를 다시 계산한다 (B, C, D, D2)
- 빈 문단이 하나만 있어도 **그 뒤 문단의 옛날 값까지** 다시 계산한다 (B, D에서 2번 문단의 1600 → 3200)
- 한글에서 열기만 하면 원본 파일은 바뀌지 않는다. 다시 계산한 값은 **저장해야** 파일에 기록된다
- 활용
  - XML을 만들거나 고칠 때 linesegarray는 계산하지 않고 빈 태그로 두면 된다 (매핑 도구, M6 편집)
  - XML을 고친 문단만 비워도 되지만, 안전하게는 전부 비운다 (D2)

**주의**
- 처음에 손으로 linesegarray를 지운 B·C는 "파일이 손상되었습니다"로 열리지 않았다. 원인은 linesegarray가 아니라 **지우면서 다른 태그(`</hp:run>`, `</hp:p>` 등)까지 지운 실수**였다. 스크립트로 정확히 지운 B·C는 정상으로 열림
- 표·2단·글상자·수식이 있는 문서에서도 같은지는 미확인

**줄바꿈 위치 관찰** (확인)
- 1번 문단 둘째 줄은 "…긴 문장으로, 본 | 문 폭을 넘겨…"처럼 **"본문" 어절 중간에서** 나뉨
- 이 문단의 문단 모양(paraPr id 0)은 `breakNonLatinWord="KEEP_WORD"`인데도 한글 어절이 나뉨 → `KEEP_WORD`가 한글 UI의 "어절" 단위를 뜻하지 않을 수 있음 (6장 미확인)

### 3.8 쪽·단 구분 (2026-11-07)

XML에는 "쪽"이나 "단"을 나타내는 요소가 없다. 쪽과 단은 한글이 렌더링할 때 정하고, 그 결과가 lineseg에 남는다.

**실험 1: 1단 문서 3쪽** (1→2쪽은 내용이 넘쳐서, 2→3쪽은 Ctrl+Enter)

| 구분 | 위치 | XML |
|---|---|---|
| 1쪽 → 2쪽 (넘침) | 한 문단(P34)이 두 쪽에 걸침 | lineseg `vertpos` 60800 → 62400 → **64000 → 0** → 1600 → 3200, 문단의 `pageBreak="0"` |
| 2쪽 → 3쪽 (Ctrl+Enter) | 새 문단(P35) | 문단에 **`pageBreak="1"`**, 첫 줄 `vertpos=0` |

- 쪽 넘김 위치 계산 (확인): 본문 높이 = 용지 높이 − 위·아래 여백 − 머리말 − 꼬리말 = 84186 − 5668 − 4252 − 4252 − 4252 = **65762**. 64000에서 시작한 줄은 65000에서 끝나 들어가고, 다음 줄(65600 + 1000 = 66600)은 넘쳐서 다음 쪽으로 감
- `pageBreak="1"` = **이 문단 앞에서 강제로 쪽을 나눔** (Ctrl+Enter). 내용이 넘쳐서 생긴 쪽 구분에는 붙지 않음
- lineseg `flags`는 쪽의 첫 줄에서도 393216 그대로 → **flags로는 쪽을 구분할 수 없음** (쪽 첫 줄 비트가 있을 것이라는 추정은 틀림)

**실험 2: 2단 문서 2쪽** (`colPr colCount="2" sameGap="2268"`, 모두 내용이 넘쳐서 이동)

| 구간 | 문단 | vertpos | horzpos | horzsize |
|---|---|---|---|---|
| 1쪽 왼쪽 단 | P0~P39 | 0 → 64000 | 0 | 20124 |
| 1쪽 오른쪽 단 | P40~P80 | **0** → 64000 | **0** | 20124 |
| 2쪽 왼쪽 단 | P81 | **0** | 0 | 20124 |

- 수정본(한 문단이 1쪽 오른쪽 단 → 2쪽 왼쪽 단에 걸치게)에서도 같음: P80의 1번째 줄 `textpos=0, vertpos=64000`(1쪽 오른쪽 단 마지막 줄) → 2번째 줄 `textpos=24, vertpos=0`(2쪽 왼쪽 단 첫 줄). 문단의 `pageBreak`·`columnBreak`는 0, flags도 393216 그대로 → **쪽이 바뀌었다는 표시는 vertpos가 0으로 돌아가는 것뿐**

- **`vertpos` = 지금 단의 본문 맨 위부터 잰 세로 위치** (확인). 단이 바뀔 때도 쪽이 바뀔 때도 0으로 돌아감. 1단 문서에서는 단이 하나라 쪽 기준과 같아 보였던 것
- **`horzpos`도 단 기준** (확인). 오른쪽 단에서도 0 → lineseg만으로는 "다음 단"과 "다음 쪽"을 구분할 수 없음
- **`horzsize` = 단 하나의 폭**: (본문 폭 42520 − 단 간격 2268) ÷ 2 = 20126, 실제 20124 (2 차이, 4.5의 글상자 안쪽 폭과 같은 패턴)

**쪽 찾는 규칙** (두 실험과 일치)

1. 본문 문단(표·글상자 안 문단 제외)의 lineseg를 문서 순서대로 따라간다
2. `vertpos`가 앞 줄보다 작아지면
   - 그 문단이 `pageBreak="1"`이면 → 다음 쪽의 첫 단
   - 아니면 → 다음 단. 단 번호가 `colCount`를 넘으면 다음 쪽의 첫 단

- 한계: 단 나누기(`columnBreak`), 문단 모양의 `pageBreakBefore`, 쪽 중간에서 구역·단 개수가 바뀌는 경우는 미확인
- 프로젝트에서는 쪽 판단을 색 렌더링으로 하고, 이 규칙은 보조로 사용
- 참고: 오픈소스 rhwp도 vertpos가 쪽(단) 상대 좌표이며 한글이 저장된 lineseg를 그대로 믿는다고 보고함 ([rhwp #5847](https://github.com/edwardkim/rhwp/issues/5847)). 한컴 포럼 답변상 linesegarray는 OWPML 표준이 아니라 HWPX 고유 정보 ([한컴디벨로퍼 포럼](https://forum.developer.hancom.com/t/owpml-hp-t/1685))

### 3.9 수식 (2026-11-09)

공식 문법 문서: 한글과컴퓨터 「한글 문서 파일 형식 – 수식」 revision 1.3 ([PDF](https://cdn.hancom.com/link/docs/한글문서파일형식_수식_revision1.3.pdf)). 명령어·기호만 설명하고 저장 형태는 다루지 않음

**XML 구조** (확인)
```
hp:run
└─ hp:equation  version="Equation Version 60" baseUnit="1200" textColor="#000000"
   │            font="HancomEQN" lineMode="CHAR" baseLine="66" numberingType="EQUATION"
   ├─ hp:sz, hp:pos (treatAsChar="1"), hp:outMargin
   ├─ hp:shapeComment  "수식입니다."
   └─ hp:script        수식 스크립트 (입력한 문법)
```
- `baseUnit` = 글자 크기 × 100 (1200 = 12pt)
- **`textColor`로 수식 색을 바꿀 수 있음** → 색 렌더링(정답 구역)에 사용
- 스크립트 앞뒤에 공백이 있으면 `xml:space="preserve"`가 붙음. `<`, `>`, `&`는 XML 이스케이프(`&lt;` 등)

**저장할 때 스크립트 변화** (25개 수식 실험, 확인)
- 일부 명령어만 정해진 대소문자로 바뀜: `OVER`→`over`, `SUP`→`sup`, `times`→`TIMES`
- 명령어 뒤 공백이 사라지고 끝 공백이 붙기도 함: `a over b` → `a overb `
- 나머지(기호 표기 `!=`·`<=`, 여러 칸 공백, 중괄호, `sinx`)는 입력 그대로 저장 → **XML의 script는 정규화된 형태가 아님**
- 한글로 열면 XML과 다를 수 있음: XML `bmatrix{1&2#3&4`(닫는 괄호 누락)를 한글 API로 읽으면 `bmatrix{1&2#3&4}`

**덩어리 규칙** (렌더링으로 확인)
- 덩어리 = **공백, 중괄호, 명령어(`over`, `sqrt`, `vec`, `^`, `_` 등)가 나오기 전까지** 이어지는 글자. `+`, `-`, `=`는 덩어리를 끊지 않음
- 명령어는 앞뒤 덩어리 전체에 걸림 (LaTeX처럼 한 글자에만 걸리지 않음)

| 입력 | 렌더링 |
|---|---|
| `x^2+1` | x의 (2+1)제곱 |
| `x^2 +1` | x² + 1 |
| `a+b over c` | (a+b)/c |
| `a + b over c` | a + b/c |
| `sqrt x+1` | √(x+1) |
| `vec a+bar x` | 화살표가 `a+` 위에 걸림 |
| `sqrt{x^2+1}` | √(x의 (2+1)제곱) (의도한 √(x²+1)이 아님) |

**VisualString: 한글이 만든 정규형** (확인)
- HWPX에는 없고, 한글 API로만 읽을 수 있음: 수식 개체(`CtrlID == "eqed"`)의 `Properties.Item("VisualString")` (ParameterSet `EqEdit`, 설명서상 "수식 비주얼 스크립트")
- 한글이 덩어리를 나눈 결과를 **모든 경계를 중괄호로 명시**해 적은 형태

| String (입력) | VisualString |
|---|---|
| `a overb ` | `{a} over {b}` |
| `x sup  2  ` | `x ^{2}` |
| `x^2+1` | `x ^{2+1}` |
| `a + b over c   ` | `a+ {b} over {c}` |
| `vec a+bar x` | `{vec{a+}} {bar{x}}` |
| `lim_{n->inf}a_n` | `lim _{n rarrow  INF } {} a _{n}` |
| `a<=b` | `a LEQ  b` |
| `\|x\|` | `vert  x vert ` |
| `left(a over b right)` | `LEFT ( {a} over {b} RIGHT )` |
| `x   +      y=z` | `x+y=z` |

- 통일되는 것: 덩어리 경계(중괄호), 같은 뜻의 명령어(`sup`→`^`, `<=`→`LEQ`, `->`→`rarrow`, `|`→`vert`), 대소문자(`INF`, `CDOT`, `LEFT`), 의미 없는 공백
- 통일되지 않는 것: 일부 공백 개수(`a !=  b`), `!=`(`neq`로 안 바뀜), `sinx`
- 한글이 넣는 표시: 빈 중괄호 `{}`(`lim`, `int` 뒤), 행렬·연립식 바깥 중괄호(`{bmatrix{…}}`)
- **고정성** (확인): VisualString을 다시 String으로 넣어 수식을 만들면 같은 VisualString이 나옴 (30/30)
- **개체 순서** (확인): `HeadCtrl`부터 `Next`로 따라간 수식 순서 = XML `<hp:script>` 문서 순서 (7/7). 머리말·표 칸·글상자 안 수식도 포함되며, 머리말 수식이 맨 앞
- **실제 데이터 확인** (2026-11-10, `equations.py gt`): exam_1 522개, exam_10 444개 모두 HeadCtrl 수식 수 = XML 수식 수, 순서대로 붙였을 때 XML 스크립트와 한글 String이 전부 일치(966/966), VisualString이 빈 수식 0개
- `!=`와 `neq`: VisualString에서 서로 바뀌지 않음 (확인). 공식 문서에서 같은 기호(≠)로 나열되므로 토큰으로 나눌 때 `neq` 하나로 맞춤 (`equations.py`)
- 시험지 데이터 중 수식 개체가 있는 문서는 exam_1·exam_10뿐 (exam_0, exam_5는 0개). 수식이 그림이나 일반 글자로 들어간 시험지가 있음

```python
ctrl = hwp.HeadCtrl
while ctrl:
    if ctrl.CtrlID == "eqed":
        p = ctrl.Properties
        p.Item("String"), p.Item("VisualString")
    ctrl = ctrl.Next
```

### 3.10 색 바꾸기와 PDF의 색 값 (2026-11-10~11)

평가용 정답 구역을 만들 때 요소마다 색을 바꿔 렌더링한다. 그때 확인한 사실.

**색을 넣는 위치** (확인)

| 요소 | 속성 | 결과 |
|---|---|---|
| 문단 글자 | `charPr textColor` | 글자색 |
| 문단 글자 칸 | `charPr shadeColor` (기본 `none`) | 글자 칸 전체가 면으로 칠해짐 (줄 높이만큼) |
| 밑줄·취소선 | `charPr`의 `underline`·`strikeout` `color` | 선 색 |
| 수식 | `hp:equation textColor` | 수식 전체 색 |
| 글상자·사각형·타원 | `lineShape color`, `hc:winBrush faceColor` | 테두리 색, 안쪽 채우기 |
| 선 | `lineShape color` | 선 색 |

- 새 글자 모양은 기존 `charPr`를 복제해 `charProperties` 끝에 추가하고 `itemCnt`를 늘리면 됨. 색만 바꾸면 줄 배치는 그대로 (test_metrics, exam_1에서 확인)

**한글 PDF는 색을 벡터 값 그대로 담는다** (확인)
- PrintToPDF로 저장한 PDF에서 글자 조각(span)의 색, 면의 채우기 색, 선 색이 XML에 넣은 `#RRGGBB` 값과 **정확히** 같음 (PyMuPDF `get_text("rawdict")`, `get_drawings()`로 읽음)
- exam_1에 서로 다른 색 720개를 넣었을 때 697개가 PDF에서 정확히 같은 값으로 발견됨 (나머지는 그려지지 않는 요소로 추정)
- 반면 300 DPI PNG에서는 글자 가장자리가 흰색과 섞여, 색이 많으면(가장 가까운 두 색 차이 1~2) 색끼리 구분할 수 없음 → 구역은 PDF의 색 값으로 찾는다
- 밑줄은 글자 칸(음영)보다 약 0.2mm 아래까지 그려짐 (확인, 2026-11-17). 그래서 밑줄까지 칠하면 밑줄 유무에 따라 구역 크기가 달라짐 → 프로젝트에서는 문단의 **음영색만** 칠함

**색칠 전후 글자 위치** (확인, 2026-11-17, `check_layout.py`)
- 색 속성만 바꾼 색칠본과 원본의 PDF 글자 위치를 비교: exam_1 16·17쪽 612글자는 **차이 0mm**
- test_metrics는 글자 내용·개수는 같고 위치 차이 최대 0.0975mm (300 DPI 약 1픽셀). 본문 글자 전체가 아주 조금 커진 것처럼 고르게 밀림 (오른쪽·아래로 갈수록 더, 글자 폭 +0.002mm), 글상자 안 글자는 차이 0. XML에서 바뀐 것은 색 속성뿐이어서 원인 미상

---

### 3.11 표 (2026-11-22)

기준 파일: 빈 문서에 기본 설정으로 표 하나를 넣고 한 가지씩 바꾼 7개 (`tbl_basic_center_aligned`, `tbl_merge`, `tbl_size`, `tbl_style`, `tbl_float`, `tbl_content`, `tbl_caption`). 칸 글자는 `A1`=1행 1열, `A2`=1행 2열, `B1`=2행 1열 (글자 = 행, 숫자 = 열)

**위치와 구조** (확인)
```
hp:p (표를 붙인 문단, 글자는 없음)
└─ hp:run
   ├─ hp:tbl  rowCnt colCnt borderFillIDRef(표 전체) textWrap="TOP_AND_BOTTOM" pageBreak="CELL" repeatHeader="1"
   │  ├─ hp:sz        표 크기 (width, height)
   │  ├─ hp:pos       배치 (treatAsChar, vertRelTo, horzRelTo, 오프셋)
   │  ├─ hp:outMargin 표 바깥 여백
   │  ├─ hp:caption   (캡션이 있을 때만)
   │  ├─ hp:inMargin  칸 안쪽 여백 기본값
   │  └─ hp:tr (행, 위에서부터)
   │     └─ hp:tc (칸, 왼쪽부터)  borderFillIDRef
   │        ├─ hp:subList  vertAlign  ← 칸 안 문단들 (본문과 같은 hp:p 구조)
   │        ├─ hp:cellAddr  colAddr rowAddr (0부터)
   │        ├─ hp:cellSpan  colSpan rowSpan
   │        ├─ hp:cellSz    width height
   │        └─ hp:cellMargin
   └─ hp:t/   (표 뒤 빈 글자)
```
- 표는 글자처럼 run 안에 들어가는 개체. 첫 문단에 넣으면 secPr·colPr run 다음 run에 들어감

**기본 배치 = 자리 차지** (확인)
- 기본으로 만든 표: `treatAsChar="0"`(글자처럼 취급 아님), `textWrap="TOP_AND_BOTTOM"`(자리 차지), `vertRelTo="PARA"`, `horzRelTo="COLUMN"`, `flowWithText="1"`, 오프셋 0 → 붙은 문단 위치에서 단 폭으로 놓이고 글과 함께 흐름
- 표 폭 = 본문 폭 − 바깥 여백 좌우 = 42520 − 283 × 2 = **41954**
- 다음 문단의 `vertpos` = 표 높이 + 바깥 여백 위아래 (23506 + 566 = 24072) → 자리 차지 표는 줄 배치에 그대로 반영됨
- 처음 `tbl_float`(가로 50mm·세로 100mm로 옮긴 표): 기준은 그대로 `PARA`/`COLUMN`이고 `horzOffset="14173"`(50mm), `vertOffset="28346"`(100mm)만 바뀜
- 다시 만든 `tbl_float`(11-23, 기준을 "쪽"으로): **`vertRelTo="PAGE"`, `horzRelTo="PAGE"`**, 오프셋 50·100mm, `textWrap="TOP_AND_BOTTOM"`·`flowWithText="1"`은 그대로. 표를 붙인 문단 다음 문단이 `vertpos=1600`(한 줄 아래)에서 시작 → 쪽 기준 표는 붙은 자리의 글 흐름을 밀지 않음
- `tbl_inline`(11-23, 글자처럼 취급): **`treatAsChar="1"`, `vertRelTo="PARA"`, `horzRelTo="PARA"`**. 표를 붙인 문단의 줄 하나가 표 높이만큼 커짐 (`vertsize` 16997 = 표 높이 16431 + 바깥 여백 566, `baseline` = 85%). 다음 문단은 그 줄 + 줄 간격 600 아래(17597)에서 시작 → 표가 큰 글자 하나처럼 줄에 들어감
- 기준 값: 한글의 "쪽" = `PAGE`, 4.4의 글상자·선(용지 기준)은 `PAPER` → "종이" = `PAPER`로 추정. 두 기준의 원점 차이(종이 왼쪽 위 vs 본문 영역 왼쪽 위)는 미확인

**크기** (확인)
- 열 너비·행 높이 목록은 따로 없고 **칸마다 `cellSz`**로 저장. 같은 열의 칸은 너비가, 같은 행의 칸은 높이가 같음. 표 `sz` = 한 행의 너비 합 × 한 열의 높이 합 (`tbl_size` 다시 만든 파일: 1열 30mm = 8503, 2열 60mm = 17007, 1행 20mm = 5669, 2행 40mm = 11338 → 표 25510 × 17007)
- 칸 안쪽 여백 기본값 좌우 510(1.8mm)·위아래 141(0.5mm), 표 바깥 여백 283(1mm)

**병합** (확인, `tbl_merge` 3×3)
- 병합으로 가려진 칸은 **`hp:tc`를 아예 쓰지 않음** (9칸 → 7개)
- 병합된 칸의 `cellAddr` = 왼쪽 위 칸 주소, `cellSpan`에 병합 수, `cellSz` = 합친 크기 (가로 2칸 27968 = 13984 × 2, 세로 2칸 13507 = 6753 + 6754)

**테두리·배경** (확인, `tbl_style`)
- 칸 모양은 header의 `hh:borderFill`(테두리 4방향 + 대각선 + 선택적 `hc:fillBrush`)로 정의하고 칸이 번호로 참조. 표를 처음 만들면 id 3(검은 실선 0.12mm)이 추가되고, 새 조합이 생길 때마다 끝에 추가
- 배경색 = `hc:fillBrush > hc:winBrush faceColor="#FFFF00"`
- 테두리 종류·굵기·색: `type="SOLID|DOUBLE_SLIM…" width="0.12 mm" color="#RRGGBB"` (굵기는 "숫자 mm" 문자열)
- **맞닿은 변은 양쪽 칸에 모두 기록**: B1을 빨간 2mm로 바꾸면 위 칸 A1의 아래 변, 오른쪽 칸 B2의 왼쪽 변도 빨간 2mm인 새 borderFill로 바뀜. A2를 이중선으로 바꿨을 때도 A1 오른쪽 변, B2 위 변이 같이 바뀜 → 매핑 도구도 맞닿은 변을 양쪽에 똑같이 써야 함
- 칸 세로 정렬 = `hp:subList vertAlign` (기본 `CENTER`, 아래 정렬 `BOTTOM`)
- **칸 안쪽 여백** (다시 만든 파일, 11-23): 여백을 지정한 칸만 `hasMargin="1"`이고 `cellMargin`에 값이 들어감 (A2: 상하좌우 850 = 3mm). 나머지 칸은 `hasMargin="0"`, `cellMargin`은 표의 `inMargin`과 같은 기본값
- **표 바깥 테두리** (다시 만든 파일): 표 자체의 `borderFillIDRef`(3)는 그대로이고, **바깥에 닿은 칸들의 바깥 변**이 이중선으로 바뀜 (A1의 위·왼쪽, A2의 위·오른쪽, B1의 왼쪽·아래, B2의 오른쪽·아래). 즉 표 테두리도 칸 테두리로 저장됨 → 매핑 도구는 표 바깥 테두리를 가장자리 칸들의 borderFill로 풀어 씀
- 처음 파일에서는 안쪽 여백이 저장되지 않았고(셀 탭 "안 여백 지정"을 체크하지 않음) 이중선이 A2 칸 네 변에 들어갔음

**칸 안 내용** (확인, `tbl_content`): 칸의 `subList` 안에 `hp:p`가 여러 개 들어가고, 수식도 본문과 똑같이 run 안 `hp:equation`

**캡션** (확인, `tbl_caption`)
```xml
<hp:caption side="TOP" fullSz="0" width="8504" gap="850" lastWidth="41954">
  <hp:subList vertAlign="TOP" ...>
    <hp:p paraPrIDRef="1" ...>
      <hp:run charPrIDRef="1">
        <hp:t>표 </hp:t>
        <hp:ctrl><hp:autoNum num="1" numType="TABLE"><hp:autoNumFormat type="DIGIT" .../></hp:autoNum></hp:ctrl>
        <hp:t> 실험 결과</hp:t>
```
- 캡션은 **표 개체 안**(`outMargin`과 `inMargin` 사이)에 있는 문단. 별도 본문 문단이 아님
- 번호는 글자가 아니라 자동 번호 컨트롤(`hp:autoNum numType="TABLE"`). 화면의 "표 1"에서 "1"은 XML에 글자로 없음
- `side` = 캡션 위치, `gap` = 표와의 간격(850 = 3mm), `lastWidth` = 표 폭
- 캡션을 넣은 파일은 표 바깥 여백이 283 → 141로 바뀜 (원인 미상)
- 같은 파일에서 글꼴 "한컴바탕"이 추가되며 **글꼴 목록 맨 앞(id 0)에 들어가고 기존 글꼴 id가 1씩 밀림**. charPr의 `fontRef`도 모두 새 번호로 바뀜 → 글꼴 목록은 끝에 추가되는 방식이 아님 (paraPr·borderFill과 다름)
- **평가 코드 영향** (확인): `hwpx_parse.py`는 표 안에서 `hp:tr`만 훑어서 캡션 문단을 요소로 만들지 않음 → 캡션 글자는 색칠·M1 채점 대상에서 빠짐. 캡션 처리 방식을 정해 평가 코드 수정 필요

**매핑 도구에 쓸 규칙 요약**
- 표 = 빈 문단의 run 안 `hp:tbl` + 뒤에 `<hp:t/>`. 기본은 자리 차지(`treatAsChar=0`, `PARA`/`COLUMN`, 오프셋 0)
- 칸은 행 순서·왼쪽부터, 가려진 칸은 생략, 칸마다 주소·병합 수·크기 기록
- 칸 모양은 borderFill 정의를 모아 번호로 참조, 맞닿은 변은 양쪽에 같은 값
- 캡션은 표 안 `hp:caption`, 번호는 `hp:autoNum`

### 3.12 그림 (2026-11-23)

기준 파일: `pic_inline`(글자처럼 취급), `pic_float`(쪽 기준). 같은 PNG(4096 × 4096 px, 300 DPI, 약 20MB)

**파일 안 저장** (확인)
- 그림 파일은 ZIP 안 **`BinData/image1.png`**에 원본 그대로, **무압축(stored)**으로 저장. ZIP 순서는 `header.xml` 다음, `section0.xml` 앞
- `Contents/content.hpf`의 manifest에 등록: `<opf:item id="image1" href="BinData/image1.png" media-type="image/png" isEmbeded="1" hashkey="…"/>`
- `hashkey`는 파일의 MD5·SHA1이 아님 (계산 방법 미상). `colorize.py`가 hashkey 없이 그림을 등록한 파일도 한글에서 정상 렌더링됨 (자기 확인 10개 1.0) → **hashkey는 생략 가능**
- 확장자 대소문자는 넣은 파일을 따르는 것으로 보임 (`pic_float`은 `image1.PNG`)
- header.xml은 바뀌지 않음 (그림은 header에 등록하지 않음)

**XML 구조** (확인)
```
hp:run
├─ hp:pic  numberingType="PICTURE" textWrap="SQUARE"(어울림) instid
│  ├─ hp:offset, hp:orgSz, hp:curSz, hp:flip, hp:rotationInfo, hp:renderingInfo(이동·크기·회전 행렬)
│  ├─ hc:img binaryItemIDRef="image1"      ← content.hpf의 item id
│  ├─ hp:imgRect (pt0~pt3 = 원래 크기의 네 꼭짓점)
│  ├─ hp:imgClip left right top bottom     ← 자르기 (안 자르면 0 ~ imgDim)
│  ├─ hp:inMargin, hp:imgDim dimwidth dimheight, hp:effects
│  ├─ hp:sz, hp:pos, hp:outMargin
│  └─ hp:shapeComment "그림입니다. 원본 그림의 이름: … 크기: 가로 4096pixel…"
└─ hp:t/
```
- 자식 순서는 4.3 도형과 같은 틀 (`offset → orgSz → curSz → … → sz → pos → outMargin → shapeComment`)

**크기 단위** (확인)
| 값 | 의미 | 이 파일 |
|---|---|---|
| `orgSz` | 원래 크기 = 픽셀 ÷ DPI × 7200 | 98280 (4096 px ÷ 300 DPI, 346.7mm) |
| `imgDim` | 픽셀 × 75 (= 96 DPI 기준 HWPUNIT) | 307200 |
| `curSz` = `sz` | 문서에 보이는 크기 | 42520 × 42527 (본문 폭에 맞춰 줄어듦) |
| `scaMatrix` | curSz ÷ orgSz | 0.4326 |

- 추가 확인 (11-23, `apple_400.png` 400 × 400 px, DPI 정보 없음 → 96 DPI로 취급): `imgDim` 30000 = 400 × 75 (확인)
- **`orgSz`는 "넣을 때의 크기"**: 넣으면서 크기를 정하면 그 크기가 `orgSz`가 되고 `curSz="0 0"`(넣은 뒤 변경 없음), `scaMatrix` 1 (`pic_twice` 첫 그림 23965, `pic_in_out_cell` 바깥 그림 10458). 넣은 뒤 크기를 바꾸면 `curSz` = 새 크기, `scaMatrix` = `curSz ÷ orgSz` (`pic_twice` 둘째 그림 0.684). 가로세로 비율을 다르게 바꾸면 e1·e5가 달라짐 (`pic_resize_crop` 0.200 / 0.519)
- **보이는 크기는 항상 `sz`**. 매핑 도구는 `orgSz` = `sz`, `curSz` = 0 0, `scaMatrix` = 단위행렬로 쓰는 것이 가장 단순 (한글이 "넣을 때 크기 그대로"로 저장하는 형태와 같음)
- **자르기** = `imgClip`, 단위는 `imgDim`과 같은 픽셀 × 75. `pic_resize_crop`: `right="19082" bottom="16487"` (전체 30000 중 오른쪽 약 36%, 아래 약 45%를 잘라냄). 안 자르면 0 ~ imgDim
- **같은 그림 두 번** (`pic_twice`): `BinData/image1.png` 하나만 저장되고 두 `hp:pic`이 같은 `binaryItemIDRef="image1"`을 참조
- **표 칸 안 그림** (`pic_in_out_cell`): 칸 `subList > hp:p > hp:run > hp:pic`. 본문과 같은 구조 (칸 안 그림은 글자처럼 취급 `PARA`/`PARA`)
- 배치 기본값은 넣는 방법에 따라 다름: `pic_twice`·`pic_in_out_cell` 바깥 그림은 `PAPER`/`PAPER`(종이 기준) + 어울림, `pic_resize_crop`은 글자처럼 취급 + `TOP_AND_BOTTOM`
- **그림 캡션** (`pic_caption`): 표 캡션과 같은 구조. `hp:pic`의 **마지막 자식**(`shapeComment` 뒤)에 `hp:caption side="BOTTOM"`, 번호는 `hp:autoNum numType="PICTURE"`, 캡션 문단은 스타일 22(캡션)·paraPr 19. 표는 `outMargin`과 `inMargin` 사이였던 것과 위치만 다름
- 평가 코드: 그림 캡션도 요소로 만들지 않음 (`hwpx_parse.py`로 확인, 그림 1개만 나옴)

**배치** (확인)
- 그림 기본 `textWrap="SQUARE"`(어울림). 표(`TOP_AND_BOTTOM`)와 다름
- 글자처럼 취급: `treatAsChar="1"`, `PARA`/`PARA`. 붙은 문단의 줄 높이 = 그림 높이 (`vertsize` 42527, `baseline` 85%)
- 쪽 기준: `treatAsChar="0"`, `PAGE`/`PAGE`, 오프셋 0 (쪽 왼쪽 위). 붙은 문단의 글자가 그림 아래(`vertpos` 42527)에서 시작 → 본문 폭 전체를 차지하는 어울림 그림이 글을 밀어냄

### 3.13 머리말·꼬리말·쪽 번호 (2026-11-23, `head_foot`)

- 셋 다 **첫 문단의 둘째 run(secPr·colPr 다음 run) 안 컨트롤**. 순서: `pageNum` → `header` → `footer` → `<hp:t/>`
```xml
<hp:ctrl><hp:pageNum pos="BOTTOM_CENTER" formatType="DIGIT" sideChar="-"/></hp:ctrl>
<hp:ctrl><hp:header id="1" applyPageType="BOTH">
  <hp:subList vertAlign="TOP" textWidth="42520" textHeight="4252"> <hp:p paraPrIDRef="9" styleIDRef="14"> … </hp:p> </hp:subList>
</hp:header></hp:ctrl>
<hp:ctrl><hp:footer id="2" applyPageType="BOTH"> <hp:subList vertAlign="BOTTOM" …> … </hp:subList> </hp:footer></hp:ctrl>
```
- 머리말·꼬리말 안은 본문과 같은 `hp:p` (스타일 14 "머리말", 글자 모양 2 = 9pt 돋움). `textWidth` = 본문 폭, `textHeight` = 머리말 높이(15mm)
- `applyPageType="BOTH"` = 양쪽(홀·짝) 쪽에 적용
- 쪽 번호는 글자가 아니라 `pageNum` 컨트롤 하나: 위치 `pos`, 숫자 형식 `formatType`, 앞뒤 꾸밈 `sideChar="-"` → 화면 "- 1 -". 쪽 번호 글자는 XML에 없음
- 평가 코드는 머리말·꼬리말과 그 안 문단을 요소로 읽음 (확인). 쪽 번호는 요소가 아님

### 3.14 각주·미주 (2026-11-23, `footnote`)

- 본문 문단의 run 안 컨트롤: `hp:ctrl > hp:footNote` / `hp:endNote` (`number`, `suffixChar="41"` = ")", `instId`)
- 안에 `subList > hp:p` (스타일 15 각주 / 16 미주, paraPr 10, 글자 모양 3 = 9pt 바탕). 내용 문단 맨 앞에 번호 컨트롤 `hp:autoNum numType="FOOTNOTE|ENDNOTE"`가 있고 그 뒤에 글자
- 이 파일에서는 컨트롤이 run 안에서 **문장 글자보다 앞**에 있음 (문장 앞에 넣었는지, 한글이 앞에 두는지는 미확인)
- 평가 코드는 각주·미주를 붙은 문단의 자식으로 읽음 (확인)

### 3.15 탭·글머리표·문단 번호 (2026-11-23, `tab_bullet_list`)

- **탭**: `hp:t` 안 `<hp:tab width="4000" leader="0" type="1"/>` (줄바꿈 `hp:lineBreak`처럼 글자 사이에 들어가는 요소). `width`는 실제 띄운 폭
- **글머리표·문단 번호는 문단 모양(paraPr)의 `hh:heading`으로 지정**, 문단 XML에는 표시가 없음
  | 문단 | paraPr `heading` |
  |---|---|
  | 보통 | `type="NONE"` |
  | 글머리표 | `type="BULLET" idRef="1" level="0"` → header `hh:bullets`의 bullet id 1 |
  | 번호 | `type="NUMBER" idRef="2" level="0"` → header `hh:numberings`의 numbering id 2 |
  | 하위 번호 | 같은 numbering, `level="1"`, `level="2"` (수준마다 paraPr가 따로 생김) |
- 글머리표 정의: `hh:bullets`가 `numberings`와 `paraProperties` 사이에 새로 생김. `char`는 사용자 정의 영역 글자(U+F06C, 기호 글꼴의 ●로 추정)
- 번호 정의: 새 `hh:numbering id="2"` 추가 (id 1은 기본 개요 번호). `paraHead`의 `level`은 1부터, 형식 `^1.`, `^1.^2.` … (2.8과 같은 `^n` 규칙). paraPr의 `level`은 0부터 → paraHead `level` = paraPr `level` + 1
- 번호 숫자·글머리 기호 글자는 XML에 없음 (한글이 그림)
- **문단 번호 3수준 다시 확인** (2026-11-24): 사용자가 만든 번호 모양은 수준마다 앞 수준 번호를 이어 붙이는 형식 — 1수준 `^1.`(1.), 2수준 `^1.^2.`(1.1.), 3수준 `^1.^2.^3.`(1.1.1.), 모두 `numFormat="DIGIT"`. 기본 개요 번호(id 1: 1. → 가. → 1) …)와 다른 새 numbering(id 2)이 생김. 정의는 10수준까지 모두 들어 있음 (10수준 글자는 `^:`로 저장, 의미 미확인)
- 수준별 문단 모양(paraPr 21~23)의 왼쪽 여백·들여쓰기가 모두 0 → 화면의 수준별 들여쓰기는 문단 여백이 아니라 번호 정의 쪽(`autoIndent`, `textOffset`)에서 나오는 것으로 보임 (렌더링 위치 미확인)
- numbering의 `start="0"`과 paraHead의 `start="1"`이 따로 있음 (paraHead 쪽이 실제 시작 번호로 추정)

### 3.16 글자 모양 변형, 탭 설정, 고정폭 빈칸, 형광펜, 단 구분선, 누름틀 (2026-11-23)

기준 파일: `char_style`, `tab_stops`, `fw_space`, `col_line`, `field` (개발용 정답 집계 `docs/xml_inventory_dev.md`에서 미확인으로 나온 요소)

**글자 모양 변형** (확인, `char_style`): 새 모양마다 charPr이 하나씩 끝에 추가됨 (id 7~13)
| 모양 | charPr 안 표시 |
|---|---|
| 굵게 | `<hh:bold/>` (offset 다음, underline 앞) |
| 기울임 | `<hh:italic/>` (같은 자리) |
| 위첨자 | `<hh:supscript/>` (**맨 끝**, shadow 다음) |
| 아래첨자 | `<hh:subscript/>` (맨 끝) |
| 자간 −10% | `hh:spacing` 7개 언어 모두 `-10` |
| 장평 80% | `hh:ratio` 7개 언어 모두 `80` |
| 다른 글꼴 | `hh:fontRef` 번호만 바뀜 |
- 자식 순서: `fontRef → ratio → spacing → relSz → offset → [bold] → [italic] → underline → strikeout → outline → shadow → [supscript|subscript]`
- **새 글꼴 "맑은 고딕"이 글꼴 목록 맨 앞(id 0)에 들어가고 기존 글꼴 id가 1씩 밀림** (3.11 "한컴바탕"과 같음). 반면 `font_and_right_align`의 "Pretendard Black"은 **맨 뒤(id 2)**에 추가됨 → 한글 이름은 가나다순 자리에, 영문 이름은 뒤에 붙는 것으로 추정 (규칙 미확정)
- **정의 번호는 한글이 저장할 때 다시 매길 수 있음** (2026-11-24 재확인): `tbl_caption`에서는 본문 문단에 새 글자·문단 모양이 생기면서 charPr·paraPr id 0에 새 정의가 들어가고 기존 정의가 모두 1씩 밀림 (스타일의 `paraPrIDRef`·`charPrIDRef`도 함께 바뀜). 반면 `char_style`에서는 새 charPr이 끝(7~13)에 붙음. 4.4 참고의 "charPr 9 → 8"과 같은 현상
- **매핑 도구 결론**: 정의 순서·번호는 한글이 다시 정하므로 신경 쓸 필요 없음. 목록 안에서 id가 겹치지 않고, 참조가 그 id를 정확히 가리키고, `itemCnt`·`fontCnt`가 실제 개수와 같기만 하면 됨 (한글에서 열기로 확인 필요)
- 형광펜은 글자 모양이 아님 (아래)

**형광펜** (확인): `hp:t` 안에 시작·끝 표시 — `<hp:t><hp:markpenBegin color="#FFFF00"/>형광펜<hp:markpenEnd/> 및 </hp:t>`. 글자 모양(charPr)은 그대로 (음영 색 `shadeColor`와 다름)

**탭 설정** (확인, `tab_stops`): 왼쪽 탭 40mm, 오른쪽 탭 150mm + 점선
```xml
<hh:tabPr id="3" autoTabLeft="0" autoTabRight="0">
  <hp:switch>
    <hp:case hp:required-namespace="…/2016/HwpUnitChar"><hh:tabItem pos="11338" type="LEFT" leader="NONE" unit="HWPUNIT"/></hp:case>
    <hp:default><hh:tabItem pos="22676" type="LEFT" leader="NONE"/></hp:default>
  </hp:switch>
  <hp:switch> … pos="42519" type="RIGHT" leader="DOT" … default pos="85038" … </hp:switch>
</hh:tabPr>
```
- 탭 위치마다 `hp:switch` 하나. **case 값이 실제 HWPUNIT**(11338 = 40mm, 42519 = 150mm)이고 default는 그 2배 → 2.9의 "case = default의 절반"도 같은 규칙으로 보임 (case가 실제 값, default는 옛 단위)
- 문단 모양이 `tabPrIDRef="3"`으로 참조. 본문의 `hp:tab`은 실제 띄운 폭(`width`)과 종류(`type` 1 왼쪽, 2 오른쪽), 채움(`leader` 0 없음, 2 점선)을 다시 적음

**고정폭 빈칸** (확인, `fw_space`): `hp:t` 안 `<hp:fwSpace/>` (탭·줄바꿈처럼 글자 사이 요소). 일반 빈칸은 그냥 공백 문자
- 평가 코드 영향: `hwpx_parse.py`가 `fwSpace`를 글자로 바꾸지 않아 빈칸이 사라진 채 비교됨 (`tab`은 `\t`, `lineBreak`는 `\n`으로 바꿈) → 예측이 일반 빈칸으로 쓰면 M1이 빈칸 수만큼 깎임

**단 구분선** (확인, `col_line`): `colPr` 안 `<hp:colLine type="SOLID" width="0.12 mm" color="#000000"/>`. 2단 `colCount="2" sameGap="2268"`(8mm)

**누름틀** (확인, `field`)
```xml
<hp:run>
  <hp:ctrl><hp:fieldBegin id="…" type="CLICK_HERE" editable="1" fieldid="…">
    <hp:parameters cnt="3"> … <hp:stringParam name="Direction">이곳을 마우스로 누르고 내용을 입력하세요.</hp:stringParam> </hp:parameters>
  </hp:fieldBegin></hp:ctrl>
  <hp:t>누름틀에 입력한 글자</hp:t>
  <hp:ctrl><hp:fieldEnd beginIDRef="(fieldBegin id)" fieldid="…"/></hp:ctrl>
  <hp:t/>
</hp:run>
```
- 입력한 글자는 시작·끝 컨트롤 사이의 일반 `hp:t`. `Direction`은 비어 있을 때 보이는 안내문 (화면에는 입력한 글자만 보임)
- PDF에서는 누름틀인지 알 수 없으므로 매핑 도구는 일반 글자로 써도 화면·글자 점수는 같음

### 3.17 개요 번호, 문단 모양 변형, 홀짝 머리말, 부가 파일 (2026-11-24)

기준 파일: `outline`, `para_variants`, `odd_even_header` (빈 문서와 ZIP 안 모든 파일을 비교)

**개요 번호** (확인, `outline`): header는 **전혀 바뀌지 않음** — 빈 문서에 이미 있는 스타일 "개요 1~3"(style 2~4)을 그대로 씀
| 문단 | 스타일 → paraPr | paraPr `heading` | 왼쪽 여백 (case / default) | 줄 배치 `horzpos` |
|---|---|---|---|---|
| 개요 1 | 2 → 2 | `OUTLINE idRef="0" level="0"` | 1000 / 2000 | 1000 |
| 개요 2 | 3 → 3 | `OUTLINE level="1"` | 2000 / 4000 | 2000 |
| 개요 3 | 4 → 4 | `OUTLINE level="2"` | 3000 / 6000 | 3000 |
- 번호 모양은 구역의 `secPr outlineShapeIDRef="1"`이 가리키는 numbering id 1: 1수준 `^1.`(DIGIT) → 2수준 `^2.`(HANGUL_SYLLABLE, 가.) → 3수준 `^3)` → `^4)`(가)) → `(^5)` → `(^6)` → ①(CIRCLED_DIGIT) → ㉮ → 자모 → 로마 소문자 (2.8과 같음)
- **문단 번호(3.15, NUMBER)와의 차이**: 개요는 `heading type="OUTLINE"`에 `idRef="0"`(구역의 개요 번호를 씀), 수준마다 앞 번호를 붙이지 않음(1. → 가. → 1)), 문단 모양에 왼쪽 여백이 수준당 10pt씩 들어 있음. 문단 번호는 문단 모양 여백이 0
- 개요 문단의 줄 배치 `flags`가 `2490368`(0x260000)으로 보통 문단 `393216`(0x60000)과 다름 → 0x200000 비트가 "번호 머리가 있는 줄"로 추정 (매핑 도구는 줄 배치를 비우므로 영향 없음)
- 개요 문단의 `hp:p id`는 0이 아닌 큰 번호(182278565, …567, …569, 2씩 증가). 3.1.1의 "id는 고유하지 않아도 됨"과 함께 의미 없는 값으로 봄

**문단 모양 변형** (확인, `para_variants`)
- 줄간격 고정값 20pt: `lineSpacing type="FIXED"` case 2000 / default 4000. 줄 배치 `spacing` = 2000 − 글자 높이 1000 = 1000, 다음 줄 `vertpos` 2000 (비율 160%일 때는 1600)
- 배분 정렬 `align horizontal="DISTRIBUTE"`, 나눔 정렬 `DISTRIBUTE_SPACE` (양쪽 `JUSTIFY`, 가운데 `CENTER`, 오른쪽 `RIGHT`, 왼쪽 `LEFT`)
- 밑줄: `underline type="BOTTOM"`(글자 아래) + `shape` = `SOLID`(실선), `DASH`(점선으로 고른 것), `WAVE`(물결). 밑줄 없음은 `type="NONE"`
- 새 글자 모양 id 순서는 쓴 순서와 다름 (점선 7, 실선 8, 물결 9가 본문에서는 실선 → 물결 → 점선 순) → 3.16 "번호는 한글이 다시 매김"과 같은 현상

**홀수·짝수 쪽 머리말** (확인, `odd_even_header`)
- 홀수 쪽 머리말 `hp:header id="1" applyPageType="ODD"`는 1쪽 첫 문단의 둘째 run, 짝수 쪽 머리말 `id="2" applyPageType="EVEN"`은 **2쪽 첫 문단**(`pageBreak="1"`)의 run 안 → 머리말 컨트롤은 **적용을 시작하는 쪽의 문단**에 들어감 (3.13 `head_foot`은 1쪽에서 만들어 둘 다 첫 문단)
- 머리말 문단 줄간격은 스타일 "머리말"(paraPr 9)의 150%, 글자 9pt → 줄 배치 `vertsize` 900, `baseline` 765
- header의 정의는 바뀌지 않음

**ZIP 안 부가 파일** (확인, 세 파일 공통)
| 파일 | 바뀌는 내용 | 매핑 도구 |
|---|---|---|
| `Contents/content.hpf` | `opf:title` = 문서 첫 줄 글자 ("개요 1", "첫 번째 문단입니다"), 만든·고친 날짜 | 빈 문서 그대로 두거나 제목만 넣어도 됨 (열림 여부 미확인) |
| `settings.xml` | `CaretPosition` = 저장할 때 커서 위치 (문단 번호·글자 위치) | 빈 문서 그대로 |
| `Preview/PrvText.txt` | 문서 앞부분 글자 (미리보기용) | 빈 문서 그대로 |
| `Preview/PrvImage.png` | 첫 쪽 미리보기 그림 | 빈 문서 그대로 |
| `version.xml`, `META-INF/*` | 변화 없음 | 그대로 |
- ZIP 안 파일 순서·압축 방식은 빈 문서와 같음 (0.5)

---

### 3.18 v0.3 매핑에서 쓰는 XML (2026-11-30, **한글 확인 전**, dev 정답 XML 관찰)

| 항목 | 정답에서 본 모양 | 매핑 도구가 쓰는 값 |
|---|---|---|
| 수식 크기·기준선 | `hp:equation@baseLine` = 상자 위에서 기준선까지 % (dev 85가 393/559개, 65·87·71 …), `hp:sz` = 저장된 상자 크기. 한글은 파일을 열 때 저장된 크기로 그리고 수식을 편집할 때만 다시 계산함 (대략값이면 처음 열 때 띄어쓰기가 틀어져 보임, 클릭하면 정상) | JSON `width`·`height`·`baseline`, 없으면 대략값·85 |
| 수식 크기와 PDF | PDF의 `HyhwpEQ` 글자 상자 합 = 실제 렌더링 범위 (정답 구역과 0.1mm 이내). 저장된 `hp:sz`는 앞뒤 공백(`` ` ``·`~`) 폭을 포함해 exam_1에서 중앙값 1.05mm 더 넓음 | — |
| 다각형 | `hp:polygon` + `hc:pt` 여러 개 (첫 점을 끝에 다시 씀), `drawText`로 글자를 담을 수 있음. 묶음 안 다각형은 `orgSz`·`curSz`·`scaMatrix`로 배율이 걸림 | 감싸는 상자 기준 HWPUNIT, 배율 1, 종이 기준 고정 |
| 둥근 모서리 | `hp:rect@ratio` (dev 0·2·10·50) | JSON `round` |
| 선 끝 모양 | `lineShape@headStyle·tailStyle` (dev는 모두 NORMAL), `headSz·tailSz` (SMALL_SMALL·MEDIUM_MEDIUM), `endCap` (FLAT·ROUND) | JSON `head`·`tail`·크기·`cap` |
| 시작 번호 | `secPr/startNum@page` (0 = 앞 구역에 이어서), `footNotePr/numbering@newNum` | JSON `startNumbers` |
| 묶음 개체 | `hp:container` 안 도형은 `hp:offset`(묶음 좌표, 음수는 2^32를 더한 값으로 저장)과 `curSz`(화면 크기). 묶음 전체에 `orgSz`→`curSz` 배율 | 스키마에 없음 (역변환은 안쪽 도형을 풀어서 옮김) |
| 선 크기 | 정답 선은 `orgSz`가 작고 `curSz`·`sz`가 실제 길이인 경우가 있음 (배율) → `startPt`·`endPt`에 배율을 곱해야 실제 끝점 | — |

## 4. 그리기 개체 (선, 사각형·글상자)

기준 파일: 빈 문서에 **선 1개 + 글자가 들어 있는 사각형(글상자) 1개**를 추가한 문서

### 4.1 위치: 문단 안의 run 안
```
hp:p (첫 문단)
├─ hp:run  ← secPr + ctrl (그대로)
├─ hp:run
│   ├─ hp:line      ← 선
│   ├─ hp:rect      ← 사각형(글상자)
│   └─ hp:t/        ← 빈 글자는 개체 뒤에 그대로 남음
└─ hp:linesegarray  ← 변화 없음
```
- 도형은 **글자처럼 run 안에 들어가는 개체**이며, 문서에 추가한 순서대로 나열됨
- 글 앞으로 띄운 도형(`treatAsChar="0"`)은 바깥 문단의 lineseg에 **영향 없음** (빈 문서와 동일한 값)

### 4.2 도형 공통 속성 (여는 태그)
| 속성 | 선 | 사각형 | 의미 |
|---|---|---|---|
| `id` | 1231507888 | 1231507890 | 개체 id |
| `instid` | 157766065 | 157766067 | 인스턴스 id |
| `zOrder` | 0 | 1 | 겹침 순서 (만든 순서대로 0, 1 …) |
| `numberingType` | PICTURE | PICTURE | 캡션 번호 종류 (그림으로 셈) |
| `textWrap` | IN_FRONT_OF_TEXT | IN_FRONT_OF_TEXT | 글 앞으로 |
| `textFlow` | BOTH_SIDES | BOTH_SIDES | 글 흐름 |

- **`id − instid = 1073741823 (0x3FFFFFFF)`** 로 두 개체 모두 정확히 일치. id는 instid에서 계산되는 값
- 개체끼리 id/instid가 2씩 차이 (중간 번호 하나는 다른 용도로 쓰이는 것으로 추정)
- 사각형만 `ratio="0"` 속성이 있음 (모서리 곡률로 추정)

### 4.3 도형 공통 자식 순서
```
offset → orgSz → curSz → flip → rotationInfo → renderingInfo
→ lineShape → [fillBrush] → shadow → [drawText]
→ (도형별 좌표) → sz → pos → outMargin → shapeComment
```
- 도형별 좌표: 선은 `hc:startPt`, `hc:endPt` / 사각형은 `hc:pt0 ~ pt3` (네 꼭짓점, 왼쪽 위부터 시계방향)
- `fillBrush`는 채우기가 있는 사각형에만 있음 (선에는 없음). 기본값 흰색 `#FFFFFF`
- `renderingInfo`의 세 행렬(이동·크기·회전)은 변형이 없으면 단위행렬 `1 0 0 / 0 1 0`
- `rotationInfo centerX/Y` = 크기의 정확히 절반 (도형 중심)
- `curSz 0, 0` = 처음 만든 크기에서 변경 없음 (추정)
- `shapeComment`는 한글이 자동으로 넣는 설명 ("선입니다.", "사각형입니다.")

### 4.4 크기와 위치
- `orgSz` = `sz` = 도형 크기
- `pos vertRelTo="PAPER" horzRelTo="PAPER"` → **용지 왼쪽 위 기준**으로 `vertOffset`, `horzOffset` 만큼 떨어진 위치
- 선 테두리 `lineShape width="33"` = 0.12mm

| 개체 | 크기 | 위치 (용지 기준) |
|---|---|---|
| 선 | 42440 × 80 (149.7mm × 0.28mm) | 가로 8524 (30.1mm), 세로 9940 (35.1mm) |
| 사각형 | 21080 × 12160 (74.4mm × 42.9mm) | 가로 8604 (30.4mm), 세로 14620 (51.6mm) |

- 선은 `startPt (0, 80)` → `endPt (42440, 0)` 으로 **아주 약간 기울어진 선** (높이 80 = 0.28mm)
- 선의 높이가 0이 아니므로, 완전한 수평선을 만들려면 startPt.y = endPt.y = 0, height = 0으로 추정

### 4.5 글상자 안의 글 (drawText)
```
hp:drawText (lastWidth = 사각형 폭)
├─ hp:subList (vertAlign="CENTER" → 세로 가운데 정렬)
│   └─ hp:p  ← 본문과 똑같은 문단 구조
│       ├─ hp:run > hp:t (글자)
│       └─ hp:linesegarray (줄마다 lineseg 1개)
└─ hp:textMargin (안쪽 여백 283 = 1mm, 상하좌우)
```
- 글상자 안 문단도 header.xml의 서식을 **같은 방식으로 참조** (`paraPrIDRef="20"` = 새로 추가된 가운데 정렬 문단)
- 글상자 안 문단의 `id="0"` (본문 문단은 큰 임의 번호)
- 줄이 여러 개면 **lineseg가 줄 수만큼** 생김

| 줄 | textpos | vertpos | 실제 글자 |
|---|---|---|---|
| 1 | 0 | 0 | "이 상자는 텍스트 박스입니다. 표와는 또 " |
| 2 | 23 | 1600 | "다른 레이아웃을 가지고 있을 것으로 " |
| 3 | 43 | 3200 | "추정됩니다." |

- `textpos` = 그 줄이 시작하는 **글자 위치(0부터, 공백 포함)**
- `vertpos` = 위에서부터 줄 위치. 한 줄마다 **vertsize + spacing = 1000 + 600 = 1600** 씩 증가
- `horzsize="20512"` = 글상자 안쪽 폭. 사각형 폭 21080 − 좌우 여백 566 = 20514 와 **2 차이** (테두리 두께 영향으로 추정)

---

### 4.6 타원 (2026-11-23, `ellipse`)

- `hp:ellipse` (`hasArcPr="0" arcType="NORMAL"`), 사각형과 같은 공통 틀: `offset → orgSz → curSz → flip → rotationInfo → renderingInfo → lineShape → fillBrush → shadow → (타원 좌표) → sz → pos → outMargin → shapeComment`
- 타원 좌표: `hc:center`(중심), `hc:ax1`(오른쪽 끝), `hc:ax2`(위쪽 끝) — 크기 33846 × 16870이면 center (16923, 8435), ax1 (33846, 8435), ax2 (16923, 0). `start1/end1/start2/end2`는 호(arc)용으로 보이는 큰 쓰레기 값 (호가 아닐 때 무시되는 것으로 추정)
- 테두리 `lineShape color="#0000FF" width="33"`(0.12mm), 채우기 `hc:fillBrush > hc:winBrush faceColor="#D9D9D9"`
- 기본 배치: 글 앞으로(`IN_FRONT_OF_TEXT`), 종이 기준(`PAPER`), `flowWithText="0"`, `allowOverlap="1"` (4장 선·글상자와 같음)

---

## 5. 두 파일 간 참조

| section0.xml | → header.xml |
|---|---|
| `hp:p paraPrIDRef="0"` | paraPr id 0 |
| `hp:p styleIDRef="0"` | style id 0 "바탕글" |
| `hp:run charPrIDRef="0"` | charPr id 0 |
| `secPr outlineShapeIDRef="1"` | numbering id 1 |
| `pageBorderFill borderFillIDRef="1"` | borderFill id 1 |
| 글상자 안 `hp:p paraPrIDRef="20"` | paraPr id 20 (가운데 정렬, 새로 추가) |

- 도형의 선 모양·채우기(`lineShape`, `fillBrush`)는 header의 borderFill을 참조하지 않고 **도형 안에 직접** 적음

header 내부: `style → paraPr / charPr`, `charPr → fontRef → font`, `charPr / paraPr → borderFill id 2`, `paraPr → tabPr`

---

## 6. 미확인 / 추정

- [x] `hp:switch`의 case 값이 default의 절반인 이유 → case가 실제 HWPUNIT, default는 2배 (탭 위치·문단 여백·고정 줄간격 모두 확인, 2.9·3.16·3.17)
- [ ] `landscape="WIDELY"` = 세로 방향인지 (가로 문서와 비교 필요)
- [ ] `lineseg flags="393216"` 의미 (글상자 안 줄도 같은 값)
- [x] `hp:p id`가 반드시 고유해야 하는지 → **아님**. Enter로 만든 문단과 글상자 안 문단은 모두 `id="0"`, 첫 문단만 큰 번호
- [ ] textpos에서 컨트롤을 8칸으로 세는지 (secPr·colPr는 확인. 도형·표가 글자처럼 들어간 문단에서 재확인 필요)
- [ ] `breakNonLatinWord="KEEP_WORD"`인데 한글 어절이 중간에서 나뉜 이유 (한글 UI의 "한글 단위: 어절/글자" 설정과 XML 값의 대응 확인 필요)
- [ ] linesegarray를 비웠을 때 표·2단·글상자·수식 문서도 정상으로 다시 계산되는지
- [ ] 단 나누기(Ctrl+Shift+Enter)가 `columnBreak="1"`로 들어가는지, 문단 모양 `pageBreakBefore="1"`일 때 문단의 `pageBreak` 값
- [ ] 쪽 중간에서 구역이나 단 개수가 바뀔 때 vertpos 동작
- [ ] 수식 `sinx`(공백 없는 함수 이름)의 렌더링, VisualString의 빈 중괄호 `{}` 의미 (`!=`와 `neq`는 서로 바뀌지 않음 확인. 2026-11-11 `equations.py probe`로 대소문자·`sinx` 확인, 사용자 확인 결과 문제없음, 출력 세부는 미기록)
- [ ] 각주·미주·바탕쪽 안 수식도 HeadCtrl 순서에 포함되는지 (exam_1·exam_10에서는 개수 일치. 각주 안 수식이 있는 문서로는 미확인)
- [ ] 그림(`hp:pic`)·표 테두리·칸 배경의 색을 PDF에서 어떻게 읽을지 (그림은 이미지라 색 값이 없음)
- [ ] test_metrics에서 색칠본 본문 글자가 최대 0.0975mm 고르게 밀린 원인 (exam_1은 0mm, 3.10)
- [ ] 한글은 저장할 때 글자 모양(charPr) 번호를 다시 매기는지, 어떤 규칙인지 (변형 문서에서 서식을 안 건드린 제목의 charPr 9 → 8, 2026-11-17)
- [ ] 바탕 글꼴도 `familyType="FCAT_GOTHIC"`로 표시되는 이유
- [ ] `endNotePr noteLine length="14692344"` 의미 (각주는 -1)
- [ ] 도형 id/instid가 2씩 증가하는 이유 (사이 번호의 용도)
- [ ] 직접 만든 도형에서 instid를 아무 값이나 써도 되는지, id = instid + 0x3FFFFFFF 를 꼭 지켜야 하는지
- [ ] 글상자 안쪽 폭 20512 vs 계산값 20514 의 2 차이
- [ ] `curSz 0, 0`의 정확한 의미 (크기 조절한 도형과 비교 필요)
- [ ] 사각형 `ratio` = 모서리 곡률인지 (둥근 사각형과 비교 필요)
- [ ] `treatAsChar="1"`(글자처럼 취급)일 때 바깥 문단 lineseg가 어떻게 바뀌는지
- [ ] ZIP 규칙 세 가지(폴더째 압축, mimetype 순서, mimetype 무압축) 중 어느 것이 열리지 않는 직접 원인인지 (하나씩 어긴 파일로 비교 필요)
- [ ] `PAGE`(쪽)와 `PAPER`(종이) 기준의 원점 차이: 같은 오프셋으로 놓았을 때 렌더링 위치 비교 필요
- [ ] 그림 manifest의 `hashkey` 계산 방법 (생략해도 열림은 확인)
- [ ] 각주·미주 컨트롤이 문장 앞에 오는 이유 (문장 끝에 넣으면 run 안 위치가 어디인지)
- [ ] 타원의 `start1/end1/start2/end2` 값을 아무 값(예: 0)으로 써도 되는지
- [ ] 글머리표 기호 U+F06C가 어느 글꼴의 어떤 모양인지, 다른 기호를 고르면 바뀌는 값
- [ ] `cellSz` 높이가 내용보다 작을 때(`tbl_float` 282 = 1mm) 한글이 최소 높이로 늘리는지
- [ ] 캡션을 넣으면 표 바깥 여백이 283 → 141로 바뀌는 이유
- [ ] 새 글꼴이 글꼴 목록 맨 앞에 들어가는 규칙 → 한글 이름(한컴바탕, 맑은 고딕)은 맨 앞, 영문 이름(Pretendard Black)은 맨 뒤 (3.16). 매핑 도구에는 영향 없음으로 판단 (번호만 맞으면 됨)
- [ ] 한글이 정의 번호(charPr·paraPr)를 다시 매기는 규칙 (3.16). 매핑 도구가 임의 순서로 써도 열리는지 확인 필요
- [ ] 문단 번호 수준별 들여쓰기가 어디서 오는지 (paraPr 여백 0, 3.15), 번호 정의 10수준의 `^:` 의미
- [ ] 줄 배치 `flags` 0x200000 비트 = 번호 머리 줄인지 (3.17)
- [ ] 매핑 도구가 `content.hpf`·`settings.xml`·`Preview`를 빈 문서 그대로 두어도 한글에서 열리는지 (3.17)

---

## 7. 업데이트 기록

- 2026-10-27: 빈 문서 header.xml, section0.xml 기준 최초 정리
- 2026-10-27: 선 + 글상자 문서 비교 → 4장 "그리기 개체" 추가, 2.9에 새 paraPr 추가 규칙, 5장 참조표에 글상자 문단 추가, 미확인 항목 6개 추가
- 2026-10-27: 0장 "배경 지식" 추가 (파일 형식 비교, header/section 역할, id/IDRef 참조 방식, XML 주석)
- 2026-10-27: 3.1.1 "문단 구분과 줄바꿈" 추가 (Shift+Enter = `<hp:lineBreak/>` 확인)
- 2026-10-27: Enter vs Shift+Enter 비교 → 문단 id 비고유 확인, vertpos 누적 규칙, textpos 컨트롤 8칸 규칙(추정) 추가
- 2026-11-07: 0.5 "HWPX 파일 묶기 (ZIP 규칙)" 추가 (Windows 탐색기 압축 금지, mimetype 순서·무압축 규칙, 다시 묶는 방법), 미확인 항목 1개 추가
- 2026-11-07: 3.7 "줄 배치 재계산 실험" 추가 (linesegarray를 비우면 한글이 다시 계산, 뒤 문단까지 재계산), textpos 16칸 규칙 확정, KEEP_WORD 관찰과 미확인 항목 2개 추가
- 2026-11-07: 3.8 "쪽·단 구분" 추가 (1단 3쪽, 2단 2쪽 실험). vertpos·horzpos는 단 기준, Ctrl+Enter = `pageBreak="1"` 확인, flags로는 쪽 구분 불가, 쪽 찾는 규칙, 미확인 항목 2개 추가
- 2026-11-09: 3.9 "수식" 추가 (XML 구조, 저장 시 변화, 덩어리 규칙, VisualString 정규형·고정성 30/30·개체 순서 7/7), 미확인 항목 2개 추가
- 2026-11-10: 3.9에 실제 데이터 확인(966/966 일치), `!=`·`neq` 결과, 수식 개체가 있는 시험지 추가
- 2026-11-11: 3.10 "색 바꾸기와 PDF의 색 값" 추가 (색 넣는 위치, PDF가 색 값을 정확히 담음, PNG 방식의 한계), 부록 A "한글 자동화로 PDF 저장" 추가, 미확인 항목 1개 추가 및 2개 갱신
- 2026-11-17: 3.10에 밑줄이 글자 칸 아래로 나오는 점, 색칠 전후 글자 위치 비교 결과 추가, 미확인 항목 2개 추가
- 2026-11-19: 부록 A에 PDF 저장 방식 변경(SaveAs PDF), 0바이트 멈춤 재시도, 보안 모듈 재등록 실패 추가
- 2026-11-22: 3.11 "표" 추가 (구조, 기본 배치 = 자리 차지, 칸 크기, 병합, 테두리·배경, 칸 안 내용, 캡션, 평가 코드가 캡션을 빠뜨리는 문제), 미확인 항목 5개 추가
- 2026-11-23: 3.11에 다시 만든 `tbl_size`(열 너비)·`tbl_float`(쪽 기준 `PAGE`)·`tbl_inline`(글자처럼 취급) 결과, `tbl_style` 설명 정정. 3.12 "그림" 추가 (BinData·content.hpf 등록, 크기 단위, 배치) / 다시 만든 `tbl_style`로 칸 안쪽 여백(`hasMargin`)과 표 바깥 테두리(가장자리 칸 변) 확인
- 2026-11-23: 3.12에 그림 크기 변경·자르기·같은 그림 두 번·칸 안 그림·그림 캡션 추가, 3.13 "머리말·꼬리말·쪽 번호", 3.14 "각주·미주", 3.15 "탭·글머리표·문단 번호", 4.6 "타원" 추가, 미확인 3개 추가
- 2026-11-23: 3.16 "글자 모양 변형, 탭 설정, 고정폭 빈칸, 형광펜, 단 구분선, 누름틀" 추가 (개발용 정답 집계에서 나온 미확인 요소)
- 2026-11-24: 실험 문서 전체 다시 확인. 3.15에 문단 번호 3수준 형식(1. / 1.1. / 1.1.1.)과 여백 0, 3.16에 글꼴 추가 위치 정정(영문 이름은 뒤)과 정의 번호 재배열, 미확인 3개 추가
- 2026-11-24: 3.17 "개요 번호, 문단 모양 변형, 홀짝 머리말, 부가 파일" 추가 (ZIP 안 모든 파일 비교). 2.9의 case/default 절반 규칙 확인 (case = 실제 값), 미확인 1개 해결·2개 추가

---

## 부록 A. 한글 자동화로 PDF 저장 (2026-11-11)

- `PrintToPDF`를 실행한 직후 `Clear(1)`로 문서를 닫으면, 큰 문서(exam_1 20쪽)에서 **PDF가 0바이트로 남을 수 있음** (확인). 작은 문서는 닫기 전에 다 써져서 드러나지 않음
- 한 번 이렇게 실패하면 숨은 한글 프로세스가 남아 **다음 실행도 계속 0바이트** (확인). `taskkill /f /im Hwp.exe`로 끈 뒤 다시 실행하면 정상
- 그래서 `render.py`는 PDF 크기가 0보다 크고 두 번 연속 같아질 때까지 기다린 뒤 문서를 닫고, 3분 안에 안 써지면 오류로 멈춤
- 2026-11-19: 같은 0바이트 멈춤이 문서를 바꿔 가며 가끔 다시 생김 (자기 확인 1차 report_0, 2차 resume_0). 60초 안에 안 써지면 한글을 끄고 다시 켜서 최대 2번 재시도하도록 바꿈
- 2026-11-19: **PDF는 `hwp.SaveAs(경로, "PDF", "")`(다른 이름으로 저장)로 만들기로 변경** (확인). PrintToPDF와 같은 색칠본에서 구역(차이 최대 1px)·글자 위치(0mm)가 같고, "인쇄 중입니다" 진행 창이 뜨지 않음
- 한글을 `Quit()` 직후 바로 다시 켜면 `RegisterModule`(보안 모듈 등록)이 실패할 수 있음 (확인). 한 번 켠 한글을 계속 쓰거나, 다시 켤 때는 잠깐 기다림
