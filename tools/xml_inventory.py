"""정답 HWPX에 실제로 나오는 XML 요소를 세어, 아직 규칙을 확인하지 않은 요소를 찾는다.

문서마다 header.xml·section*.xml의 요소 수, 주요 속성 값, 컨트롤 종류를 세고,
docs/hwpx xml rule.md 에 이름이 나오는지(= 규칙을 확인했는지)를 함께 표시한다.

사용법 (저장소 맨 위에서):
    python tools\\xml_inventory.py                    ← 개발용 10개
    python tools\\xml_inventory.py --split all        ← 51개 전체 (요소 종류만 보는 용도)
    python tools\\xml_inventory.py --only exam_1 report_0
    python tools\\xml_inventory.py 파일1.hwpx 파일2.hwpx   ← 아무 HWPX나
    --baseline 빈문서.hwpx  ← 빈 문서에도 있는 요소(템플릿에 이미 있는 것)를 따로 표시

결과 (--out, 기본 xml_inventory_{split}/):
    summary.md   요소별 전체 개수·나온 문서 수·규칙 문서 확인 여부 (미확인 먼저)
    elements.csv 요소 × 문서 개수
    attrs.csv    주요 속성 값(배치·글머리표·줄간격 등) × 문서 개수
    ctrls.csv    hp:ctrl 안 컨트롤 종류 × 문서 개수

정답 HWPX는 문서 전체를 센다 (평가 쪽만 자르지 않음).
"""
import argparse
import csv
import json
import re
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from lxml import etree

ROOT = Path(__file__).resolve().parent.parent

PREFIX = {
    "http://www.hancom.co.kr/hwpml/2011/paragraph": "hp",
    "http://www.hancom.co.kr/hwpml/2016/paragraph": "hp10",
    "http://www.hancom.co.kr/hwpml/2011/head": "hh",
    "http://www.hancom.co.kr/hwpml/2011/core": "hc",
    "http://www.hancom.co.kr/hwpml/2011/section": "hs",
    "http://www.hancom.co.kr/hwpml/2011/app": "ha",
    "http://www.hancom.co.kr/hwpml/2011/master-page": "hm",
    "http://www.hancom.co.kr/hwpml/2011/history": "hhs",
}

# 값 분포를 볼 속성: 배치, 글머리표·번호, 줄간격, 정렬, 다단, 번호 종류 등
ATTRS = {
    "textWrap", "treatAsChar", "vertRelTo", "horzRelTo", "flowWithText",
    "colCount", "numType", "applyPageType",
}
POS_ATTR_TAGS = {"pageNum"}          # pos는 쪽 번호 위치만 (탭 위치 숫자는 제외)
TYPE_ATTR_TAGS = {"heading", "lineSpacing", "underline", "strikeout", "outline",
                  "shadow", "leftBorder", "pageBreak", "autoNumFormat"}
ALIGN_TAGS = {"align"}


def qname(el) -> str:
    q = etree.QName(el)
    return f"{PREFIX.get(q.namespace, q.namespace or '')}:{q.localname}"


def find_split_docs(data: Path, split: str, only):
    sp = json.loads((data / "split.json").read_text(encoding="utf-8"))
    ids = only or (sp["dev"] + sp["test"] if split == "all" else sp[split])
    cats = {}
    for p in data.iterdir():
        if p.is_dir() and p.name.endswith(")") and "(" in p.name:
            cats[p.name[p.name.rindex("(") + 1:-1].strip()] = p
    out, missing = {}, []
    for d in ids:
        path = cats.get(d.rsplit("_", 1)[0], data / "__없음__") / f"{d}.hwpx"
        (out.__setitem__(d, path) if path.is_file() else missing.append(str(path)))
    return out, missing


def scan(path: Path):
    elements, attrs, ctrls = Counter(), Counter(), Counter()
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist()
                 if n == "Contents/header.xml" or re.fullmatch(r"Contents/section\d+\.xml", n)]
        bins = [n for n in z.namelist() if n.startswith("BinData/")]
        for n in names:
            root = etree.fromstring(z.read(n))
            part = "header" if n.endswith("header.xml") else "section"
            for el in root.iter():
                if not isinstance(el.tag, str):
                    continue
                q = qname(el)
                elements[(part, q)] += 1
                local = etree.QName(el).localname
                for a, v in el.attrib.items():
                    a = etree.QName(a).localname
                    if a in ATTRS or (a == "type" and local in TYPE_ATTR_TAGS) or \
                            (a == "pos" and local in POS_ATTR_TAGS) or \
                            (a == "horizontal" and local in ALIGN_TAGS):
                        attrs[f"{q}@{a}={v}"] += 1
                if local == "ctrl":
                    for c in el:
                        if isinstance(c.tag, str):
                            ctrls[qname(c)] += 1
        for b in bins:
            elements[("bindata", "BinData/*" + Path(b).suffix.lower())] += 1
    return elements, attrs, ctrls


def documented(q: str, rule_text: str) -> bool:
    if q.startswith("BinData/"):
        return "BinData" in rule_text
    prefix, local = q.split(":", 1)
    if f"{prefix}:{local}" in rule_text:
        return True
    # 접두어 없이 적은 경우 (예: "grid → startNum → visibility"). 영문 단어 경계만 확인
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(local)}(?![A-Za-z0-9_])", rule_text) is not None


def write_matrix(path: Path, counters: dict, keys, key_name: str):
    docs = list(counters)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow([key_name, "합계", "문서 수"] + docs)
        for k in keys:
            row = [counters[d].get(k, 0) for d in docs]
            w.writerow([k if isinstance(k, str) else " ".join(k), sum(row), sum(1 for x in row if x)] + row)


def main():
    ap = argparse.ArgumentParser(description="정답 HWPX의 XML 요소 집계")
    ap.add_argument("files", nargs="*", help="HWPX 파일 (주면 split 대신 이 파일들)")
    ap.add_argument("--data", default=str(ROOT / "data"))
    ap.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--rule", default=str(ROOT / "docs" / "hwpx xml rule.md"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--baseline", default=None, help="빈 한글 문서 HWPX (템플릿 요소 표시용)")
    a = ap.parse_args()

    if a.files:
        docs = {Path(f).stem: Path(f) for f in a.files}
        label = "files"
    else:
        docs, missing = find_split_docs(Path(a.data), a.split, a.only)
        for m in missing:
            print(f"[없음] {m}")
        label = a.split
    if not docs:
        sys.exit("집계할 HWPX가 없습니다.")
    rule_text = Path(a.rule).read_text(encoding="utf-8") if Path(a.rule).is_file() else ""
    if not rule_text:
        print(f"알림: 규칙 문서를 찾지 못해 확인 여부를 표시하지 않습니다 ({a.rule})")

    E, A, C = {}, {}, {}
    for d, p in docs.items():
        try:
            E[d], A[d], C[d] = scan(p)
            print(f"[완료] {d}: 요소 종류 {len(E[d])}")
        except (zipfile.BadZipFile, etree.XMLSyntaxError) as e:
            print(f"[실패] {d}: {e}")
    if not E:
        sys.exit("읽은 문서가 없습니다.")

    base = set()
    if a.baseline:
        be, _, _ = scan(Path(a.baseline))
        base = set(be)
    out = Path(a.out or f"xml_inventory_{label}")
    out.mkdir(parents=True, exist_ok=True)
    tot_e = Counter(); doc_e = Counter()
    for c in E.values():
        tot_e.update(c); doc_e.update(set(c))
    keys = sorted(tot_e, key=lambda k: (k[0], -tot_e[k]))
    write_matrix(out / "elements.csv", E, keys, "구분 요소")
    for name, M in (("attrs.csv", A), ("ctrls.csv", C)):
        tot = Counter()
        for c in M.values():
            tot.update(c)
        write_matrix(out / name, M, sorted(tot, key=lambda k: -tot[k]), "항목")

    n = len(E)
    lines = [f"# XML 요소 집계 ({label}, 문서 {n}개)", "",
             "규칙 확인 = `docs/hwpx xml rule.md`에 요소 이름이 나오는지 (이름만 비교하므로 참고용). "
             "빈 문서 = 빈 한글 문서에도 있는 요소 (템플릿에 이미 들어 있음)", ""]
    for part in ("section", "header", "bindata"):
        ks = [k for k in keys if k[0] == part]
        if not ks:
            continue
        ks.sort(key=lambda k: (documented(k[1], rule_text) if rule_text else True, -doc_e[k], -tot_e[k]))
        lines += [f"## {part}", "", "| 요소 | 합계 | 문서 수 | 규칙 확인 | 빈 문서 |", "|---|---|---|---|---|"]
        for k in ks:
            mark = ("✓" if documented(k[1], rule_text) else "**미확인**") if rule_text else ""
            lines.append(f"| `{k[1]}` | {tot_e[k]} | {doc_e[k]}/{n} | {mark} | {'○' if k in base else ''} |")
        lines.append("")
    totc = Counter(); docc = Counter()
    for c in C.values():
        totc.update(c); docc.update(set(c))
    if totc:
        lines += ["## 컨트롤 (hp:ctrl 안)", "", "| 컨트롤 | 합계 | 문서 수 |", "|---|---|---|"]
        lines += [f"| `{k}` | {totc[k]} | {docc[k]}/{n} |" for k in sorted(totc, key=lambda k: -totc[k])]
        lines.append("")
    (out / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    unk = [k for k in keys if rule_text and not documented(k[1], rule_text) and k not in base]
    print("-" * 40)
    print(f"문서 {n}개, 요소 종류 {len(keys)}개, 규칙 미확인(빈 문서에 없는 것) {len(unk)}개 → {out / 'summary.md'}")


if __name__ == "__main__":
    main()
