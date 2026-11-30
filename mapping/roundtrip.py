"""왕복 검증: 정답 HWPX → (hwpx2ir) JSON → (ir2hwpx) HWPX → 정답과 비교

스키마 v0.2 + 매핑 도구로 표현할 수 있는 최대치를 잰다. 에이전트가 아닌 오프라인 검증이라 정답(data/)을 읽는다.

    python mapping/roundtrip.py --exp hslee_roundtrip_1130 [--docs exam_1 resume_0] [--split dev]

하는 일 (문서마다):
    1. 평가 쪽 범위: data/gt/{doc}/zones/zones.json에서 평가 쪽에 보이는 본문 요소가 속한 최상위 문단의
       처음~끝만 남김 (입력 PDF가 평가 쪽만 담은 것과 맞춤. 머리말·꼬리말 안 요소는 범위 계산에서 뺌)
    2. hwpx2ir → results/{exp}/work/{doc}/ir.json (+ 그림), 손실 목록
    3. ir2hwpx → results/{exp}/pred/{doc}.hwpx  (Windows에서 eval/run_eval.py로 실제 점수)
    4. 오프라인 비교 (한글 없이): 요소 종류·글자 순서 맞추기, 글자 오류율, 문단·글자 모양 정의 일치(M4-a 방식),
       스타일 묶음 일치(M4-b 방식), 정의에서 자주 다른 속성
    → results/{exp}/roundtrip.json, roundtrip.md
"""
import argparse
import difflib
import glob
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "eval"))
from hwpx2ir import hwpx_to_ir  # noqa: E402
from ir2hwpx import convert  # noqa: E402
from hwpx_parse import parse_hwpx  # noqa: E402
from metrics import Styles, _best_pairs, _strip_refs, edit_distance, norm_text  # noqa: E402

HF_KINDS = {"header", "footer"}


def find_gt(doc: str) -> Path:
    hits = [p for p in glob.glob(str(ROOT / "data" / "*" / f"{doc}.hwpx")) if "/gt/" not in p]
    if not hits:
        raise FileNotFoundError(f"정답 HWPX 없음: {doc}")
    return Path(hits[0])


def keep_range(els: list, zones: dict):
    """평가 쪽에 보이는 본문 요소가 속한 최상위 문단 범위 ((구역, 문단), (구역, 문단))"""
    kind = {e.eid: e.kind for e in els}
    parent = {e.eid: e.parent for e in els}

    def in_hf(eid):
        while eid is not None:
            if kind.get(eid) in HF_KINDS:
                return True
            eid = parent.get(eid)
        return False
    vis = [(e.section, e.path[0]) for e in els
           if zones.get(e.eid, {}).get("parts") and not in_hf(e.eid) and e.kind not in HF_KINDS]
    return (min(vis), max(vis)) if vis else None


def flat(d, prefix="") -> dict:
    """정의 [태그, 속성, 자식] → {경로: 값}"""
    tag, attrs, kids = d
    out = {f"{prefix}{tag}@{k}": v for k, v in attrs.items()}
    seen = Counter()
    for c in kids:
        seen[c[0]] += 1
        out.update(flat(c, f"{prefix}{tag}/{c[0]}[{seen[c[0]]}]/" if seen[c[0]] > 1 else f"{prefix}{tag}/"))
        if not c[1] and not c[2]:
            out[f"{prefix}{tag}/{c[0]}"] = "있음"
    return out


def def_diff(a, b) -> list:
    fa, fb = flat(_strip_refs(a)), flat(_strip_refs(b))
    return sorted(k for k in set(fa) | set(fb) if fa.get(k) != fb.get(k))


def compare(gt_hwpx: Path, rt_hwpx: Path, gt_zones: dict, keep) -> dict:
    g_all, r_all = parse_hwpx(gt_hwpx), parse_hwpx(rt_hwpx)
    gkind = {e.eid: e.kind for e in g_all}
    gpar = {e.eid: e.parent for e in g_all}

    def in_hf(eid, kind, par):
        while eid is not None:
            if kind.get(eid) in HF_KINDS:
                return True
            eid = par.get(eid)
        return False
    rkind = {e.eid: e.kind for e in r_all}
    rpar = {e.eid: e.parent for e in r_all}
    # 정답은 평가 쪽에 보이는 것, 예측은 전부. 머리말·꼬리말 안은 양쪽 다 뺌 (정답 구역은 머리말을 색칠하지 않아 비교가 어긋남)
    g = [e for e in g_all if gt_zones.get(e.eid, {}).get("parts") and not in_hf(e.eid, gkind, gpar)]
    r = [e for e in r_all if not in_hf(e.eid, rkind, rpar)]
    sig = lambda e: f"{e.kind}|{norm_text(e.text)[:200]}"
    sm = difflib.SequenceMatcher(None, [sig(e) for e in g], [sig(e) for e in r], autojunk=False)
    pairs = [(g[b.a + k], r[b.b + k]) for b in sm.get_matching_blocks() for k in range(b.size)]
    # 종류만 같은 것도 짝 (글자가 다른 문단): 맞춰지지 않은 구간을 종류 순서로
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "replace":
            sub = difflib.SequenceMatcher(None, [e.kind for e in g[i1:i2]], [e.kind for e in r[j1:j2]], autojunk=False)
            for b in sub.get_matching_blocks():
                pairs += [(g[i1 + b.a + k], r[j1 + b.b + k]) for k in range(b.size)]
    paired_g = {a.eid for a, _ in pairs}

    # 글자 오류율 (문단, 문서 순서로 이어 붙임)
    gt_text = " ".join(norm_text(e.text) for e in g if e.kind == "paragraph")
    rt_text = " ".join(norm_text(e.text) for e in r if e.kind == "paragraph")
    cer = edit_distance(gt_text, rt_text) / max(1, len(gt_text)) if len(gt_text) < 30000 else None

    # 스타일 (문단 짝만)
    gs, rs = Styles(gt_hwpx), Styles(rt_hwpx)
    para_pairs = [(a, b) for a, b in pairs if a.kind == b.kind == "paragraph"]
    same_para = same_char = same_both = 0
    diff_para, diff_char = Counter(), Counter()
    g_groups, r_groups = {}, {}
    for a, b in para_pairs:
        gc, rc = gs.main_char(a), rs.main_char(b)
        sp = gs.para_key(a) == rs.para_key(b)
        sc = gs.char_key(gc) == rs.char_key(rc)
        same_para += sp
        same_char += sc
        same_both += sp and sc
        if not sp and a.para_pr in gs.para and b.para_pr in rs.para:
            diff_para.update(def_diff(gs.para[a.para_pr], rs.para[b.para_pr]))
        if not sc and gc in gs.char and rc in rs.char:
            diff_char.update(def_diff(gs.char[gc], rs.char[rc]))
        g_groups.setdefault((a.para_pr, gc), set()).add(a.eid)
        r_groups.setdefault((b.para_pr, rc), set()).add(a.eid)
    n_para = sum(1 for e in g if e.kind == "paragraph")
    # 구조: 짝의 바로 위 그릇 종류가 같은가
    same_parent = sum(1 for a, b in pairs if gkind.get(gpar.get(a.eid)) == rkind.get(rpar.get(b.eid)))
    return {
        "gt_visible": len(g), "rt_elements": len(r), "paired": len(pairs),
        "gt_kinds": dict(Counter(e.kind for e in g)), "rt_kinds": dict(Counter(e.kind for e in r)),
        "unpaired_gt": dict(Counter(e.kind for e in g if e.eid not in paired_g)),
        "text_cer": None if cer is None else round(cer, 4),
        "paragraphs": n_para, "para_pairs": len(para_pairs),
        "m4a_like": round(same_both / max(1, n_para), 4),
        "para_def_same": round(same_para / max(1, len(para_pairs)), 4),
        "char_def_same": round(same_char / max(1, len(para_pairs)), 4),
        "m4b_like": round(_best_pairs(g_groups, r_groups) / max(1, n_para), 4),
        "struct_like": round(same_parent / max(1, len(g)), 4),
        "para_def_diff_top": diff_para.most_common(12),
        "char_def_diff_top": diff_char.most_common(12),
        "keep": keep,
    }


def main():
    ap = argparse.ArgumentParser(description="정답 HWPX 왕복 검증 (스키마 v0.2 + 매핑 도구의 최대치)")
    ap.add_argument("--exp", required=True)
    ap.add_argument("--split", default="dev", choices=["dev"])
    ap.add_argument("--docs", nargs="+")
    a = ap.parse_args()
    split = json.loads((ROOT / "data" / "split.json").read_text(encoding="utf-8"))
    docs = a.docs or split[a.split]
    exp = ROOT / "results" / a.exp
    report = {}
    for d in docs:
        print(f"[{d}]", flush=True)
        gt = find_gt(d)
        zf = ROOT / "data" / "gt" / d / "zones" / "zones.json"
        zones = json.loads(zf.read_text(encoding="utf-8"))["zones"]
        keep = keep_range(parse_hwpx(gt), zones)
        work = exp / "work" / d
        pages = split["docs"][d].get("pages")
        losses = hwpx_to_ir(gt, work / "ir.json", work / "images", keep, pages[0] if pages else None)
        errs = convert(work / "ir.json", exp / "pred" / f"{d}.hwpx", work)
        rec = {"keep": keep, "losses": dict(sorted(losses.items(), key=lambda x: -x[1])), "convert_errors": errs}
        if not errs:
            rec["compare"] = compare(gt, exp / "pred" / f"{d}.hwpx", zones, keep)
            c = rec["compare"]
            print(f"   짝 {c['paired']}/{c['gt_visible']}, 글자 오류율 {c['text_cer']}, M4-a식 {c['m4a_like']}, "
                  f"M4-b식 {c['m4b_like']}, 손실 {sum(losses.values())}건", flush=True)
        else:
            print(f"   변환 오류 {len(errs)}개: {errs[:2]}")
        report[d] = rec
    (exp / "roundtrip.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    write_md(exp / "roundtrip.md", a.exp, report)
    print(f"→ {exp / 'roundtrip.md'}")


def write_md(path: Path, exp: str, report: dict):
    L = [f"# 왕복 검증 {exp}", "", "정답 HWPX → hwpx2ir → ir2hwpx → 정답과 오프라인 비교 (한글 렌더링 없음, 실제 점수는 run_eval.py)", "",
         "| 문서 | 짝/정답 요소 | 글자 오류율 | 문단 정의 같음 | 글자 정의 같음 | M4-a식 | M4-b식 | 그릇 같음 | 손실 건수 |",
         "|---|---|---|---|---|---|---|---|---|"]
    tot = Counter()
    for d, r in report.items():
        c = r.get("compare")
        n = sum(r["losses"].values())
        if not c:
            L.append(f"| {d} | 변환 오류 {len(r['convert_errors'])} | | | | | | | {n} |")
            continue
        L.append(f"| {d} | {c['paired']}/{c['gt_visible']} | {c['text_cer']} | {c['para_def_same']} | {c['char_def_same']} | "
                 f"{c['m4a_like']} | {c['m4b_like']} | {c['struct_like']} | {n} |")
        for k, v in r["losses"].items():
            tot[k] += v
    L += ["", "## 손실 (스키마로 표현하지 못한 것, 전체 합)", "", "| 건수 | 내용 |", "|---|---|"]
    L += [f"| {v} | {k} |" for k, v in tot.most_common()]
    pd, cd = Counter(), Counter()
    for r in report.values():
        c = r.get("compare") or {}
        pd.update(dict(c.get("para_def_diff_top", [])))
        cd.update(dict(c.get("char_def_diff_top", [])))
    L += ["", "## 문단 모양 정의에서 자주 다른 속성 (짝 수)", "", "| 짝 수 | 속성 |", "|---|---|"]
    L += [f"| {v} | `{k}` |" for k, v in pd.most_common(15)]
    L += ["", "## 글자 모양 정의에서 자주 다른 속성 (짝 수)", "", "| 짝 수 | 속성 |", "|---|---|"]
    L += [f"| {v} | `{k}` |" for k, v in cd.most_common(15)]
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
