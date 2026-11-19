"""수식 정규화(VisualString) + 토큰 + M2

M2 = 1 - min(1, (수식별 토큰 편집 거리 합 + 구역 밖 예측 수식 토큰 수) / 정답 전체 토큰 수)

VisualString은 HWPX에 없고 한글 API로만 읽을 수 있다.
  - render.py가 렌더링하면서 같이 저장함           → out_dir/equations.json
  - 정답은 렌더링을 다시 하지 않고 이것만 뽑음     → python equations.py gt
  - 파일 하나만                                     → python equations.py extract a.hwpx a_eq.json

사용법:
    python equations.py gt                         # split.json의 모든 정답 → data/gt/{doc}/equations.json
    python equations.py gt --only exam_0 exam_5
    python equations.py extract a.hwpx a_eq.json [b.hwpx b_eq.json ...]
    python equations.py tokens "{a} over {b}"      # 토큰 나누기 확인
    python equations.py vocab                      # 저장된 정답 수식 전체의 토큰 종류·횟수 (한글 불필요)
    python equations.py probe "sum" "SUM" "a!=b"   # 한글에서 수식을 만들어 VisualString 확인
    python equations.py compare gt_eq.json pred_eq.json
        # 임시 확인용: 수식을 순서대로 짝지어 M2 계산 (구역 짝짓기는 match.py에서)

equations.json:
    {"source": 파일 이름, "count": 수식 수,
     "equations": [{"index": 0, "string": 입력 스크립트, "visual": VisualString, "tokens": [...]}, ...]}
    순서 = 한글 HeadCtrl 순서 = XML <hp:script> 순서 = hwpx_parse의 수식 요소 순서
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# ------------------------------------------------------------------ 토큰
# 한글 수식 명령어 (대소문자 무시하고 찾음)
# 여기 있는 단어는 한 토큰, 없는 영문자 묶음은 글자마다 한 토큰 (xy = x, y)
#
# 출처 1: 공식 문서 「한글 문서 파일 형식 – 수식」 rev 1.3의 명령어·예약어·기호 이름 표
#   https://cdn.hancom.com/link/docs/한글문서파일형식_수식_revision1.3.pdf
#   (PDF 글자 추출이라 그리스 소문자 표가 빠져 있어 대문자 이름의 소문자형으로 보충)
OFFICIAL = """
rm it bold scale
sin cos coth log tan cot ln lg sec cosec max min csc arcsin lim Lim arccos arctan exp Exp arc
sinh det gcd cosh tanh mod asin acos atan lcm
if for and hom ker deg arg dim Pr
TIMES OVER ATOP SQRT SUP SUB INT OINT SUM BIGG UNION INTER PROD SMALL NOT REL BUILDREL
CASES PILE LPILE RPILE EQALIGN CHOOSE BINOM MATRIX col lcol rcol PMATRIX BMATRIX DMATRIX
LSUB LSUP LADDER SLADDER LONGDIV COLOR DINT TINT ODINT OTINT
acute grave dot ddot hat check bar vec dyad under arch tilde
Alpha Beta Gamma Delta Epsilon Zeta Eta Theta Iota Kappa Lambda Mu Nu Xi Omicron Pi Rho
Sigma Tau Upsilon Phi Chi Psi Omega
ALEPH HBAR IMATH JMATH OHM ELL LITER WP IMAG ANGSTROM
vartheta varpi varsigma varupsilon varphi varepsilon
COPROD CAP SQCAP SQCUP OPLUS OMINUS OTIMES ODOT OSLASH VEE WEDGE SUBSET SUPSET SUBSETEQ
SUPSETEQ IN OWNS notin LEQ GEQ SQSUBSET SQSUPSET SQSUBSETEQ SQSUPSETEQ LLL PREC SUCC UPLUS
PLUSMINUS MINUSPLUS DIV DIVIDE CIRC BULLET AST STAR BIGCIRC EMPTYSET THEREFORE BECAUSE
IDENTICAL EXIST neq DOTEQ image REIMAGE SIM APPROX SIMEQ CONG EQUIV ASYMP ISO DIAMOND DSUM
FORALL prime PARTIAL inf LNOT PROPTO XOR TRIANGLED DAGGER DDAGGER
larrow rarrow uparrow downarrow udarrow lrarrow nwarrow searrow nearrow swarrow
hookleft hookright mapsto vert
cdots LDOTS VDOTS DDOTS TRIANGLE ANGLE MSANGLE SANGLE RTANGLE VDASH HLEFT BOT TOP MODELS
LAPLACE CENTIGRADE FAHRENHEIT LSLANT RSLANT att hund thou well base benzene
from to LEFT RIGHT
"""
# 출처 2: 한글이 실제로 만든 VisualString에서 확인했지만 출처 1 추출본에 없던 것
OBSERVED = """
CDOT
SMALLINTER
"""
COMMANDS = {w.lower() for w in (OFFICIAL + OBSERVED).split()}

_TOKEN = re.compile(r"[A-Za-z]+|\S")   # 영문자 묶음 또는 그 밖의 글자 하나 (숫자도 한 자리씩)


def tokenize(visual: str) -> list:
    """VisualString → 토큰 목록. 공백은 경계로만 쓰고 버림. 대소문자는 그대로 둔다
    (VisualString이 명령어 대소문자를 이미 통일하고, 그리스 문자는 대소문자가 다른 글자)"""
    out = []
    for m in _TOKEN.finditer(visual or ""):
        t = m.group()
        if t[0].isascii() and t[0].isalpha() and len(t) > 1 and t.lower() not in COMMANDS:
            out.extend(t)                  # 모르는 영문자 묶음 = 변수 글자들
        else:
            out.append(t)
    # 같은 기호인데 VisualString이 통일하지 않는 표기 (공식 문서에서 같은 기호로 나열)
    i, norm = 0, []
    while i < len(out):
        if out[i] == "!" and i + 1 < len(out) and out[i + 1] == "=":
            norm.append("neq")              # != = neq (≠)
            i += 2
        else:
            norm.append(out[i].lower() if out[i].lower() == "neq" else out[i])
            i += 1
    return norm


def unknown_words(visual: str) -> list:
    """명령어 목록에 없어 글자마다 쪼개진 영문자 묶음 (sinx 같은 경우, 목록 보강용)"""
    return [t for t in re.findall(r"[A-Za-z]{2,}", visual or "") if t.lower() not in COMMANDS]


def edit_distance(a: list, b: list) -> int:
    """토큰 목록 간 편집 거리 (삽입·삭제·바꾸기 각 1)"""
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def m2(pairs, out_tokens: int = 0):
    """pairs: [(정답 토큰, 예측 토큰)] 정답 수식마다 하나. 예측 토큰 = 그 구역에 든 예측 수식들을 이어 붙인 것
    (예측이 없으면 []). out_tokens: 구역 밖 예측 수식의 토큰 수 합.
    반환: dict, 정답 수식이 없으면 None (해당 없음 → 평균에서 제외)"""
    total = sum(len(g) for g, _ in pairs)
    if total == 0:
        return None
    edits = sum(edit_distance(g, p) for g, p in pairs)
    err = (edits + out_tokens) / total
    return {"score": 1 - min(1.0, err), "error_rate": err, "edits": edits,
            "out_tokens": out_tokens, "gt_tokens": total, "equations": len(pairs)}


# ------------------------------------------------------------------ 저장·연결

def save_equations(eqs: list, path: Path, source: str = ""):
    data = {"source": source, "count": len(eqs),
            "equations": [{"index": i, "string": e["string"], "visual": e["visual"],
                           "tokens": tokenize(e["visual"])} for i, e in enumerate(eqs)]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def load_equations(path: Path) -> list:
    return json.loads(Path(path).read_text(encoding="utf-8"))["equations"]


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s or "").lower()


def link(elements: list, eqs: list) -> dict:
    """hwpx_parse 요소 목록의 수식에 equations.json을 순서대로 붙인다. 반환: {eid: 수식 dict}
    XML 스크립트와 한글 String이 다르면 경고만 출력 (예: 한글이 닫는 괄호를 채워 읽는 경우)"""
    xml_eqs = [e for e in elements if e.kind == "equation"]
    if len(xml_eqs) != len(eqs):
        print(f"경고: XML 수식 {len(xml_eqs)}개, 한글 수식 {len(eqs)}개 (개수가 다름, 앞에서부터 짝지음)")
    out = {}
    for e, q in zip(xml_eqs, eqs):
        if _squash(e.script) != _squash(q["string"]):
            print(f"경고: {e.eid} 스크립트 다름  XML={e.script!r}  한글={q['string']!r}")
        out[e.eid] = q
    return out


# ------------------------------------------------------------------ 실행

def cmd_extract(args):
    from render import Hangul
    if len(args.pairs) % 2:
        sys.exit("HWPX 파일과 저장할 JSON을 짝지어 넣으세요.")
    hwp = Hangul(args.module_name, args.show)
    try:
        for src, dst in zip(args.pairs[::2], args.pairs[1::2]):
            src = Path(src).resolve()
            if src.suffix.lower() != ".hwpx" or not src.is_file():
                print(f"건너뜀: {src} (.hwpx 파일이 아니거나 없음)")
                continue
            if not hwp.open(src):
                print(f"실패: {src} (한글에서 열기 실패)")
                continue
            try:
                eqs = hwp.equations()
            finally:
                hwp.hwp.Clear(1)
            save_equations(eqs, Path(dst), src.name)
            print(f"{src.name}: 수식 {len(eqs)}개 → {dst}")
    finally:
        hwp.quit()


def cmd_gt(args):
    from render import Hangul
    from render_gt import find_sources
    data_root = Path(args.data).resolve()
    if not (data_root / "split.json").is_file():
        sys.exit(f"오류: {data_root / 'split.json'}이 없습니다. --data로 data 폴더 위치를 넣어 주세요.")
    print(f"data 폴더: {data_root}")
    split = json.loads((data_root / "split.json").read_text(encoding="utf-8"))
    doc_ids = args.only or list(split["docs"])
    found, missing, _ = find_sources(data_root, doc_ids)
    for d, p in missing:
        print(f"없음: {d} ({p})")
    from collections import Counter
    from hwpx_parse import parse_hwpx
    words, empty = Counter(), []
    hwp = Hangul(args.module_name, args.show)
    try:
        for d in doc_ids:
            if d not in found:
                continue
            if not hwp.open(found[d]):
                print(f"{d}: 한글에서 열기 실패")
                continue
            try:
                eqs = hwp.equations()
            finally:
                hwp.hwp.Clear(1)
            dst = data_root / "gt" / d / "equations.json"
            save_equations(eqs, dst, found[d].name)
            n_xml = sum(e.kind == "equation" for e in parse_hwpx(found[d]))
            mark = "" if n_xml == len(eqs) else f"   <-- 개수 다름 (XML {n_xml}개)"
            print(f"{d}: 수식 {len(eqs)}개{mark}")
            if n_xml == len(eqs) and eqs:
                link(parse_hwpx(found[d]), eqs)          # 스크립트가 다르면 경고 출력
            for i, q in enumerate(eqs):
                if q["string"].strip() and not (q["visual"] or "").strip():
                    empty.append(f"{d}#{i}")
                words.update(unknown_words(q["visual"]))
    finally:
        hwp.quit()
    print(f"\nVisualString이 비어 있는 수식: {len(empty)}개 {empty[:20]}")
    print("글자마다 쪼갠 영문자 묶음 (명령어인데 목록에 없으면 알려 주세요):")
    for w, c in words.most_common(40):
        print(f"  {w:15} {c}회")


def cmd_tokens(args):
    toks = tokenize(args.visual)
    print(f"{len(toks)}개: {toks}")


def cmd_probe(args):
    """스크립트를 한글에서 수식으로 만들어 VisualString을 본다 (정규화가 되는지 확인용)"""
    from render import Hangul
    hwp = Hangul(args.module_name, args.show)
    h = hwp.hwp
    try:
        h.Clear(1)
        for s in args.scripts:
            pset = h.HParameterSet.HEqEdit
            h.HAction.GetDefault("EquationCreate", pset.HSet)
            pset.HSet.SetItem("String", s)
            h.HAction.Execute("EquationCreate", pset.HSet)
            h.HAction.Run("BreakPara")
        eqs = hwp.equations()
        for s, q in zip(args.scripts, eqs):
            print(f"{s!r:24} → {q['visual']!r:28} 토큰 {tokenize(q['visual'])}")
        h.Clear(1)
    finally:
        hwp.quit()


def cmd_vocab(args):
    """저장된 equations.json들의 VisualString을 지금 규칙으로 다시 나눠, 나온 토큰을 모두 센다 (한글 불필요)"""
    from collections import Counter
    files = sorted(Path(args.data).resolve().glob("gt/*/equations.json"))
    cmds, split, other, n = Counter(), Counter(), Counter(), 0
    for f in files:
        for q in load_equations(f):
            n += 1
            v = q["visual"] or ""
            split.update(unknown_words(v))
            for t in tokenize(v):
                if len(t) > 1:
                    cmds[t] += 1
                elif not (t.isascii() and t.isalnum()):
                    other[t] += 1
    print(f"equations.json {len(files)}개, 수식 {n}개\n")
    print(f"[명령어로 본 토큰] {len(cmds)}종")
    print("  " + ", ".join(f"{t}({c})" for t, c in cmds.most_common()))
    print(f"\n[기호·괄호 토큰] {len(other)}종")
    print("  " + ", ".join(f"{t}({c})" for t, c in other.most_common()))
    print(f"\n[글자마다 쪼갠 영문자 묶음] {len(split)}종 (명령어인데 여기 있으면 COMMANDS에 추가)")
    print("  " + ", ".join(f"{t}({c})" for t, c in split.most_common()))


def cmd_compare(args):
    gt, pred = load_equations(args.gt), load_equations(args.pred)
    pairs = []
    for i in range(len(gt)):
        g = gt[i]["tokens"]
        p = pred[i]["tokens"] if i < len(pred) else []
        pairs.append((g, p))
        d = edit_distance(g, p)
        print(f"{i:3d} 거리 {d:2d}/{len(g):2d}  정답={gt[i]['visual']!r}")
        if d:
            print(f"{'':16}예측={pred[i]['visual'] if i < len(pred) else '(없음)'!r}")
    extra = sum(len(q["tokens"]) for q in pred[len(gt):])
    r = m2(pairs, extra)
    if r is None:
        print("정답 수식 없음 → M2 해당 없음")
    else:
        print(f"\nM2 = {r['score']:.4f}  (오류율 {r['error_rate']:.4f} = (편집 {r['edits']} + 남는 예측 토큰 "
              f"{r['out_tokens']}) / 정답 토큰 {r['gt_tokens']})")


def main():
    ap = argparse.ArgumentParser(description="수식 VisualString 추출과 M2")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("extract", "gt"):
        s = sub.add_parser(name)
        s.add_argument("--module-name", default="FilePathCheckerModule")
        s.add_argument("--show", action="store_true")
        if name == "extract":
            s.add_argument("pairs", nargs="+", help="HWPX JSON HWPX JSON ...")
        else:
            # 기본값: 이 파일(scripts/) 바로 위 폴더의 data/ → 어느 폴더에서 실행해도 같음
            s.add_argument("--data", default=str(Path(__file__).resolve().parent.parent / "data"))
            s.add_argument("--only", nargs="*")
    s = sub.add_parser("tokens"); s.add_argument("visual")
    s = sub.add_parser("probe")
    s.add_argument("scripts", nargs="+")
    s.add_argument("--module-name", default="FilePathCheckerModule")
    s.add_argument("--show", action="store_true")
    s = sub.add_parser("vocab")
    s.add_argument("--data", default=str(Path(__file__).resolve().parent.parent / "data"))
    s = sub.add_parser("compare"); s.add_argument("gt"); s.add_argument("pred")
    args = ap.parse_args()
    {"extract": cmd_extract, "gt": cmd_gt, "tokens": cmd_tokens, "vocab": cmd_vocab, "probe": cmd_probe,
     "compare": cmd_compare}[args.cmd](args)


if __name__ == "__main__":
    main()
