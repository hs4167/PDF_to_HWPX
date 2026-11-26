"""평가 지표 M0, M1, M3, M4-a, M4-b, M5 (나머지 지표는 같은 틀에 이어서 추가)

입력: 정답 HWPX + 정답 구역 폴더, 예측 HWPX + 예측 구역 폴더 (둘 다 zonemap.py 출력)
  - 짝짓기는 match.py 규칙(글자 우선, 2026-11-27)을 그대로 다시 돌린다
  - 요소 번호(E0, E1 ...)는 hwpx_parse 순서이므로 HWPX를 다시 읽어 글자 등 내용을 가져온다

사용법 (scripts 폴더에서, 한글 불필요):
    python metrics.py test_metrics.hwpx tm\\gt test_metrics_pred.hwpx tm\\pred -o tm\\scores.json

지표 (Plan.md 4.2~4.3):
  M0 파일 유효성   예측 구역(zones.json)이 있으면 1. zonemap.py는 한글에서 열기·PDF 저장에 실패하면
                   zones.json을 만들지 않으므로, "한글에서 열려 렌더링됨" = 1. HWPX를 읽을 수 없어도 0
  M1 텍스트 정확도  1 - min(1, (구역별 편집 거리 합 + 구역 밖 예측 글자 수) / 정답 전체 글자 수)
                   - 정답 글자: 문단 구역의 글자 (수식·글상자 자체는 글자 없음, 수식은 M2)
                   - 예측 글자: 그 구역에 배정된 예측 문단들의 글자를 예측 문서 순서로 이어 붙임
                   - 문단이 아닌 정답 구역에 배정된 예측 문단의 글자는 전부 삽입 오류
                   - 공백은 연속된 것을 하나로 줄이고 앞뒤를 자름 (줄바꿈·탭도 공백 하나)
  M5 위치 일치     (선 제외) 정답 구역마다 IoU(정답 구역, 배정된 예측 요소들을 감싸는 상자)의 합
                   / (정답 구역 수 + 구역 밖 예측 요소 수)
  M3 구조 정확도   종류와 소속이 모두 같은 구역 수 / (정답 구역 수 + 구역 밖 예측 요소 수)
                   - 구역에 배정된 예측 요소 중 하나라도 "종류 같음 + 소속 같음"이면 맞음
                   - 소속 같음: 예측 요소의 그릇이 배정된 정답 구역 = 정답 요소의 그릇 (둘 다 본문이면 같음)
  M4-a 스타일 일치 (문단 구역만) 문단 모양 정의 + 대표 글자 모양 정의(글자 수가 가장 많은 것)가
                   모두 같은 구역 수 / (정답 문단 구역 수 + 구역 밖 예측 문단 수)
                   - 정의는 번호가 아니라 내용으로 비교 (한글이 저장할 때 번호를 다시 매기므로).
                     글꼴은 이름으로, xxxIDRef 속성은 비교에서 뺌
     M4-a 강조     2 × 양쪽 모두 강조된 글자 수 / (정답 강조 글자 수 + 예측 강조 글자 수)
                   - 강조 = 굵게·기울임·밑줄·취소선. 공백을 뺀 글자를 정답·예측 사이에서 맞대어 셈
  M4-b 스타일 공유 (문단 구역만) 같은 (문단 모양 번호, 대표 글자 모양 번호)를 쓰는 구역끼리 묶고,
                   정답 묶음과 예측 묶음을 겹침이 최대가 되게 1:1로 짝지어
                   함께 속한 구역 수 / (정답 문단 구역 수 + 구역 밖 예측 문단 수)
  최종 점수        M0 × Mk (M0 = 0이면 모든 지표 0)
"""
import argparse
import difflib
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hwpx_parse import load_styles, parse_hwpx    # noqa: E402
from match import load_zones, match, overlap      # noqa: E402
from equations import link, load_equations, m2 as m2_score, tokenize   # noqa: E402
import objsim                                     # noqa: E402

OBJECT_KINDS = {"picture", "table", "line", "rect", "ellipse", "textbox"}   # M7 대상
TAU_MM = 5.0                                       # 선 허용 거리 τ (임시값, Plan 5. 미정)

TEXT_KINDS = {"paragraph"}                         # M1에서 글자를 가진 요소


# ------------------------------------------------------------------ 공통

def norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def edit_distance(a: str, b: str) -> int:
    """글자 단위 편집 거리 (삽입·삭제·바꾸기 각 1)"""
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def union_zone(zones: dict, eids: list) -> dict:
    """예측 요소 여러 개를 쪽별로 감싸는 상자 하나로"""
    by_page = {}
    for e in eids:
        for p in zones[e]["parts"]:
            b = by_page.get(p["page"])
            x0, y0, x1, y1 = p["bbox_px"]
            by_page[p["page"]] = [x0, y0, x1, y1] if b is None else \
                [min(b[0], x0), min(b[1], y0), max(b[2], x1), max(b[3], y1)]
    return {"parts": [{"page": k, "bbox_px": v} for k, v in sorted(by_page.items())]}


# ------------------------------------------------------------------ 지표

def m1(gt_zones, pred_zones, gt_els, pred_els, r):
    gt_text = {e.eid: norm_text(e.text) for e in gt_els if e.kind in TEXT_KINDS}
    pred_text = {e.eid: norm_text(e.text) for e in pred_els if e.kind in TEXT_KINDS}
    order = {e.eid: i for i, e in enumerate(pred_els)}
    rows, edits, total = [], 0, 0
    for ge, gz in gt_zones.items():
        if not gz["parts"]:
            continue                                  # 평가 쪽에 안 보이는 정답 요소
        g = gt_text.get(ge, "")
        ps = sorted((p for p in r["assign"][ge] if p in pred_text), key=order.get)
        p = " ".join(pred_text[x] for x in ps)
        if not g and not p:
            continue                                  # 글자가 없는 구역 (수식·글상자·선)
        d = edit_distance(g, p)
        edits += d
        total += len(g)
        rows.append({"gt": ge, "pred": ps, "gt_chars": len(g), "edits": d})
    out_chars = sum(len(pred_text[p]) for p in r["out_of_zone"] if p in pred_text)
    if total == 0:
        return None, rows
    cer = (edits + out_chars) / total
    return {"score": 1 - min(1.0, cer), "cer": cer, "edits": edits, "out_chars": out_chars,
            "gt_chars": total}, rows


def m5(gt_zones, pred_zones, r):
    rows, s, n = [], 0.0, 0
    for ge, gz in gt_zones.items():
        if not gz["parts"] or gz["kind"] == "line":
            continue
        ps = [p for p in r["assign"][ge] if pred_zones[p]["kind"] != "line"]
        iou = overlap(gz, union_zone(pred_zones, ps))[1] if ps else 0.0
        s += iou
        n += 1
        rows.append({"gt": ge, "kind": gz["kind"], "pred": ps, "iou": round(iou, 4)})
    out = [p for p in r["out_of_zone"] if pred_zones[p]["kind"] != "line"]
    if n == 0:
        return None, rows
    return {"score": s / (n + len(out)), "iou_sum": round(s, 4), "zones": n, "out_of_zone": len(out)}, rows


def m2(gt_zones, pred_zones, gt_els, pred_els, gt_dir, pred_dir, r):
    """수식: 정답 수식 구역마다 (정답 토큰, 배정된 예측 수식들의 토큰을 이어 붙인 것)의 편집 거리.
    구역 밖 예측 수식, 그리고 수식이 아닌 정답 구역에 배정된 예측 수식의 토큰은 모두 오류(삽입)로 더함"""
    def tokens(els, d):
        f = Path(d) / "equations.json"
        if not f.is_file():
            return {}
        # 저장된 tokens 대신 VisualString을 지금 규칙으로 다시 나눔 (규칙이 바뀌어도 정답·예측이 같은 규칙)
        return {eid: tokenize(q["visual"]) for eid, q in link(els, load_equations(f)).items()}
    gt_tok, pred_tok = tokens(gt_els, gt_dir), tokens(pred_els, pred_dir)
    order = {e.eid: i for i, e in enumerate(pred_els)}
    pairs, rows, stray = [], [], 0
    for ge, gz in gt_zones.items():
        if not gz["parts"]:
            continue
        ps = sorted((p for p in r["assign"][ge] if pred_zones[p]["kind"] == "equation"), key=order.get)
        if gz["kind"] != "equation":
            stray += sum(len(pred_tok.get(p, [])) for p in ps)   # 엉뚱한 구역에 들어간 예측 수식
            continue
        g = gt_tok.get(ge, [])
        p = [t for x in ps for t in pred_tok.get(x, [])]
        pairs.append((g, p))
        rows.append({"gt": ge, "pred": ps, "gt_tokens": len(g), "pred_tokens": len(p)})
    out = sum(len(pred_tok.get(p, [])) for p in r["out_of_zone"] if pred_zones[p]["kind"] == "equation")
    res = m2_score(pairs, out + stray)
    if res:
        res["stray_tokens"] = stray
    return res, rows


def _zoned_ancestor(eid, parent_of, zones):
    """구역이 있는(평가 쪽에 보이는) 가장 가까운 조상. 머리말처럼 색칠하지 않는 그릇은 건너뜀"""
    p = parent_of.get(eid)
    while p is not None and not (p in zones and zones[p]["parts"]):
        p = parent_of.get(p)
    return p


def m3(gt_zones, pred_zones, gt_els, pred_els, r):
    """종류와 소속 비교. 소속 같음 = 바로 위 그릇의 종류가 같고,
    구역이 있는 가장 가까운 조상끼리 짝지어져 있음 (예측 조상이 배정된 정답 구역 = 정답 조상)"""
    g_par = {e.eid: e.parent for e in gt_els}
    p_par = {e.eid: e.parent for e in pred_els}
    g_kind = {e.eid: e.kind for e in gt_els}
    p_kind = {e.eid: e.kind for e in pred_els}
    rows, ok, n = [], 0, 0
    for ge, gz in gt_zones.items():
        if not gz["parts"]:
            continue
        n += 1
        hit = False
        g_anc = _zoned_ancestor(ge, g_par, gt_zones)
        for p in r["assign"][ge]:
            pz = pred_zones[p]
            if pz["kind"] != gz["kind"]:
                continue
            same_parent_kind = g_kind.get(g_par.get(ge)) == p_kind.get(p_par.get(p))
            p_anc = _zoned_ancestor(p, p_par, pred_zones)
            mapped = None if p_anc is None else (r["pred"].get(p_anc) or {}).get("gt")
            if same_parent_kind and mapped == g_anc:
                hit = True
                break
        ok += hit
        rows.append({"gt": ge, "kind": gz["kind"], "parent": gz["parent"], "pred": r["assign"][ge],
                     "pred_kinds": [pred_zones[p]["kind"] for p in r["assign"][ge]], "ok": hit})
    out = len(r["out_of_zone"])
    if n == 0:
        return None, rows
    return {"score": ok / (n + out), "correct": ok, "zones": n, "out_of_zone": out}, rows


# ------------------------------------------------------------------ 스타일 (M4)

def _strip_refs(d):
    """정의에서 다른 목록을 번호로 가리키는 속성(xxxIDRef)을 뺀다 (문서마다 번호가 다르므로)"""
    tag, attrs, kids = d
    return [tag, {k: v for k, v in attrs.items() if not k.endswith("IDRef")}, [_strip_refs(c) for c in kids]]


def _key(d):
    return json.dumps(_strip_refs(d), ensure_ascii=False, sort_keys=True)


def _emph(d) -> bool:
    """글자 모양 정의가 강조(굵게·기울임·밑줄·취소선)인가"""
    for tag, attrs, _ in d[2]:
        if tag in ("bold", "italic"):
            return True
        if tag == "underline" and attrs.get("type", "NONE") != "NONE":
            return True
        if tag == "strikeout" and attrs.get("shape", "NONE") != "NONE":
            return True
    return False


class Styles:
    def __init__(self, hwpx):
        s = load_styles(hwpx)
        self.char, self.para = s["char"], s["para"]

    def main_char(self, e):
        """글자 수가 가장 많은 글자 모양 번호"""
        c = Counter()
        for text, cp in e.runs:
            c[cp] += len(re.sub(r"\s", "", text))
        return c.most_common(1)[0][0] if c else None

    def para_key(self, e):
        return _key(self.para[e.para_pr]) if e.para_pr in self.para else None

    def char_key(self, cp):
        return _key(self.char[cp]) if cp in self.char else None

    def emph_string(self, e):
        """공백을 뺀 글자와, 글자마다 강조 여부"""
        chars, flags = [], []
        for text, cp in e.runs:
            em = cp in self.char and _emph(self.char[cp])
            for ch in re.sub(r"\s", "", text):
                chars.append(ch)
                flags.append(em)
        return "".join(chars), flags


def _best_pairs(gt_groups: dict, pred_groups: dict):
    """정답 묶음과 예측 묶음을 겹침 합이 최대가 되게 1:1로 짝짓기"""
    gk, pk = list(gt_groups), list(pred_groups)
    w = [[len(gt_groups[a] & pred_groups[b]) for b in pk] for a in gk]
    try:
        from scipy.optimize import linear_sum_assignment
        import numpy as np
        rows, cols = linear_sum_assignment(-np.array(w)) if gk and pk else ([], [])
        return sum(w[i][j] for i, j in zip(rows, cols))
    except ImportError:                                  # scipy가 없으면 큰 겹침부터 차례로 (근사)
        cells = sorted(((w[i][j], i, j) for i in range(len(gk)) for j in range(len(pk))), reverse=True)
        used_i, used_j, s = set(), set(), 0
        for v, i, j in cells:
            if v and i not in used_i and j not in used_j:
                used_i.add(i); used_j.add(j); s += v
        return s


def m4(gt_zones, pred_zones, gt_els, pred_els, gt_st, pred_st, r):
    gmap = {e.eid: e for e in gt_els}
    pmap = {e.eid: e for e in pred_els}
    order = {e.eid: i for i, e in enumerate(pred_els)}
    rows, ok, n = [], 0, 0
    both = g_emph = p_emph = 0
    gt_groups, pred_groups = {}, {}
    for ge, gz in gt_zones.items():
        if not gz["parts"] or gz["kind"] != "paragraph":
            continue
        n += 1
        g = gmap[ge]
        gid = (g.para_pr, gt_st.main_char(g))
        gt_groups.setdefault(gid, set()).add(ge)
        ps = sorted((p for p in r["assign"][ge] if pred_zones[p]["kind"] == "paragraph"), key=order.get)
        # M4-a: 대표 예측 문단(글자가 가장 많은 것)의 정의 비교
        same = False
        if ps:
            p = max((pmap[x] for x in ps), key=lambda e: len(e.text))
            same = (gt_st.para_key(g) == pred_st.para_key(p)
                    and gt_st.char_key(gid[1]) == pred_st.char_key(pred_st.main_char(p)))
            pred_groups.setdefault((p.para_pr, pred_st.main_char(p)), set()).add(ge)
        ok += same
        # M4-a 강조: 글자를 맞대어 양쪽 모두 강조된 글자 수
        gs, gf = gt_st.emph_string(g)
        ps_s, ps_f = "", []
        for x in ps:
            s_, f_ = pred_st.emph_string(pmap[x])
            ps_s += s_
            ps_f += f_
        g_emph += sum(gf)
        p_emph += sum(ps_f)
        b = 0
        for blk in difflib.SequenceMatcher(None, gs, ps_s, autojunk=False).get_matching_blocks():
            b += sum(1 for k in range(blk.size) if gf[blk.a + k] and ps_f[blk.b + k])
        both += b
        rows.append({"gt": ge, "pred": ps, "style_same": same, "gt_emph": sum(gf), "pred_emph": sum(ps_f),
                     "both_emph": b})
    out_p = [p for p in r["out_of_zone"] if pred_zones[p]["kind"] == "paragraph"]
    p_emph += sum(sum(pred_st.emph_string(pmap[p])[1]) for p in out_p)
    if n == 0:
        return None, None, rows
    m4a = {"score": ok / (n + len(out_p)), "same": ok, "zones": n, "out_of_zone": len(out_p),
           "emphasis": (None if g_emph + p_emph == 0 else
                        {"score": 2 * both / (g_emph + p_emph), "both": both, "gt": g_emph, "pred": p_emph})}
    shared = _best_pairs(gt_groups, pred_groups)
    m4b = {"score": shared / (n + len(out_p)), "shared": shared, "zones": n, "out_of_zone": len(out_p),
           "gt_groups": len(gt_groups), "pred_groups": len(pred_groups)}
    return m4a, m4b, rows


def m7(gt_zones, pred_zones, gt_els, pred_els, gt_dir, pred_dir, r, tau=TAU_MM):
    """비텍스트 개체: Σ 종류 일치 × IoU × 내용 유사도 / (정답 개체 수 + 구역 밖 예측 개체 수)
    선은 IoU 항을 1로 두고 끝점 거리만, 사각형·타원·글상자는 내용 유사도를 1로 둠 (미정)"""
    gt_pages = json.loads((Path(gt_dir) / "zones.json").read_text(encoding="utf-8")).get("pages")
    pred_pages = json.loads((Path(pred_dir) / "zones.json").read_text(encoding="utf-8")).get("pages")
    g_pdf, p_pdf = Path(gt_dir) / "original.pdf", Path(pred_dir) / "original.pdf"

    def pdf_page(pages, k):
        return pages[k - 1] if pages else k

    rows, total, n = [], 0.0, 0
    for ge, gz in gt_zones.items():
        if not gz["parts"] or gz["kind"] not in OBJECT_KINDS:
            continue
        n += 1
        best = {"score": 0.0}
        for p in r["assign"][ge]:
            pz = pred_zones[p]
            if pz["kind"] != gz["kind"]:
                continue
            iou = overlap(gz, pz)[1]
            info = {"pred": p, "iou": round(iou, 4)}
            if gz["kind"] == "line":
                ge_ends = next((q.get("ends_mm") for q in gz["parts"] if q.get("ends_mm")), None)
                pe_ends = next((q.get("ends_mm") for q in pz["parts"] if q.get("ends_mm")), None)
                if ge_ends and pe_ends:
                    sim, dist = objsim.line_sim(ge_ends, pe_ends, tau)
                    info.update(content=round(sim, 4), dist_mm=round(dist, 3))
                else:
                    sim = 0.0
                    info.update(content=0.0, note="끝점 정보 없음")
                score = sim                                 # 선은 IoU 항 = 1
            elif gz["kind"] == "table":
                sim = objsim.teds(objsim.table_tree(gt_els, ge), objsim.table_tree(pred_els, p))
                info["content"] = round(sim, 4)
                score = iou * sim
            elif gz["kind"] == "picture":
                if g_pdf.is_file() and p_pdf.is_file():
                    gp, pp = gz["parts"][0], pz["parts"][0]
                    a = objsim.crop_gray(g_pdf, pdf_page(gt_pages, gp["page"]), gp["bbox_px"])
                    b = objsim.crop_gray(p_pdf, pdf_page(pred_pages, pp["page"]), pp["bbox_px"])
                    sim = objsim.ssim(a, b)
                else:
                    sim = 1.0
                    info["note"] = "original.pdf 없음 → 내용 유사도 1로 둠"
                info["content"] = round(sim, 4)
                score = iou * sim
            else:                                           # 사각형·타원·글상자: 내용 유사도 미정 → 1
                score = iou
            info["score"] = round(score, 4)
            if score >= best["score"]:
                best = info
        total += best["score"]
        rows.append({"gt": ge, "kind": gz["kind"], **best})
    out = [p for p in r["out_of_zone"] if pred_zones[p]["kind"] in OBJECT_KINDS]
    if n == 0:
        return None, rows
    return {"score": total / (n + len(out)), "sum": round(total, 4), "objects": n, "out_of_zone": len(out),
            "tau_mm": tau}, rows


def evaluate(gt_hwpx, gt_dir, pred_hwpx, pred_dir, tau=TAU_MM):
    gt_zones = load_zones(Path(gt_dir) / "zones.json")
    gt_els = parse_hwpx(gt_hwpx)

    # M0: 예측이 한글에서 열려 렌더링됐는가 (zones.json 존재) + HWPX를 읽을 수 있는가
    reason = None
    pred_zones_path = Path(pred_dir) / "zones.json"
    if not pred_zones_path.is_file():
        reason = "예측 구역(zones.json) 없음: 한글에서 열기 또는 PDF 저장 실패"
    else:
        try:
            pred_els = parse_hwpx(pred_hwpx)
        except Exception as ex:                       # 깨진 ZIP·XML
            reason = f"HWPX를 읽을 수 없음: {ex}"
    if reason:
        zero = {"score": 0.0}
        return {"M0": {"score": 0, "reason": reason}, "M1": zero, "M2": zero, "M3": zero, "M4a": zero,
                "M4b": zero, "M5": zero, "M7": zero}

    pred_zones = load_zones(pred_zones_path)
    dpi = json.loads((Path(gt_dir) / "zones.json").read_text(encoding="utf-8")).get("dpi", 300)
    r = match(gt_zones, pred_zones, gt_els, pred_els, gt_dir, pred_dir, dpi=dpi)   # 글자 우선 (match.py)
    s1, rows1 = m1(gt_zones, pred_zones, gt_els, pred_els, r)
    s2, rows2 = m2(gt_zones, pred_zones, gt_els, pred_els, gt_dir, pred_dir, r)
    s3, rows3 = m3(gt_zones, pred_zones, gt_els, pred_els, r)
    s4a, s4b, rows4 = m4(gt_zones, pred_zones, gt_els, pred_els, Styles(gt_hwpx), Styles(pred_hwpx), r)
    s5, rows5 = m5(gt_zones, pred_zones, r)
    s7, rows7 = m7(gt_zones, pred_zones, gt_els, pred_els, gt_dir, pred_dir, r, tau)
    return {"M0": {"score": 1}, "M1": s1, "M2": s2, "M3": s3, "M4a": s4a, "M4b": s4b, "M5": s5, "M7": s7,
            "detail": {"M1": rows1, "M2": rows2, "M3": rows3, "M4": rows4, "M5": rows5, "M7": rows7, "match": r}}


def main():
    ap = argparse.ArgumentParser(description="평가 지표 M0, M1, M3, M4-a, M4-b, M5")
    ap.add_argument("gt_hwpx")
    ap.add_argument("gt_dir", help="정답 zonemap.py 출력 폴더")
    ap.add_argument("pred_hwpx")
    ap.add_argument("pred_dir", help="예측 zonemap.py 출력 폴더")
    ap.add_argument("-o", "--out", default="scores.json")
    ap.add_argument("--tau", type=float, default=TAU_MM, help="선 허용 거리 τ (mm, 임시값)")
    args = ap.parse_args()

    res = evaluate(args.gt_hwpx, args.gt_dir, args.pred_hwpx, args.pred_dir, args.tau)
    Path(args.out).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"M0 파일 유효성: {res['M0']['score']}" + (f"  ({res['M0']['reason']})" if res['M0'].get('reason') else ""))
    if res["M0"]["score"]:
        d = res["detail"]
        m = res["M1"]
        if m is None:
            print("M1 텍스트 정확도: 해당 없음 (정답 글자 없음)")
        else:
            print(f"M1 텍스트 정확도: {m['score']:.4f}  (CER {m['cer']:.4f} = (편집 {m['edits']} + 구역 밖 글자 "
                  f"{m['out_chars']}) / 정답 글자 {m['gt_chars']})")
            for row in d["M1"]:
                if row["edits"]:
                    print(f"    g:{row['gt']} ← {['p:' + p for p in row['pred']]}  편집 {row['edits']} / {row['gt_chars']}글자")
        m = res["M2"]
        if m is None:
            print("M2 수식 정확도: 해당 없음 (정답 수식 없음)")
        else:
            print(f"M2 수식 정확도: {m['score']:.4f}  (오류율 {m['error_rate']:.4f} = (편집 {m['edits']} + 구역 밖·엉뚱한 구역 "
                  f"토큰 {m['out_tokens']}) / 정답 토큰 {m['gt_tokens']}, 수식 {m['equations']}개)")
        m = res["M3"]
        if m is None:
            print("M3 구조 정확도: 해당 없음")
        else:
            print(f"M3 구조 정확도: {m['score']:.4f}  (맞음 {m['correct']} / (정답 구역 {m['zones']} + 구역 밖 {m['out_of_zone']}))")
            for row in d["M3"]:
                if not row["ok"]:
                    print(f"    g:{row['gt']} ({row['kind']}, 소속 {row['parent']}) ← "
                          f"{[f'p:{p} ({k})' for p, k in zip(row['pred'], row['pred_kinds'])]}")
        m = res["M4a"]
        if m is None:
            print("M4-a 스타일 일치: 해당 없음 (정답 문단 없음)")
        else:
            print(f"M4-a 스타일 일치: {m['score']:.4f}  (같음 {m['same']} / (정답 문단 {m['zones']} + 구역 밖 문단 {m['out_of_zone']}))")
            e = m["emphasis"]
            if e:
                print(f"     강조 글자: {e['score']:.4f}  (2 × 양쪽 강조 {e['both']} / (정답 {e['gt']} + 예측 {e['pred']}))")
            for row in d["M4"]:
                if not row["style_same"] or row["gt_emph"] != row["both_emph"] or row["pred_emph"] != row["both_emph"]:
                    print(f"    g:{row['gt']} ← {['p:' + p for p in row['pred']]}  모양 같음 {row['style_same']}, "
                          f"강조 정답 {row['gt_emph']} / 예측 {row['pred_emph']} / 양쪽 {row['both_emph']}")
        m = res["M4b"]
        if m is not None:
            print(f"M4-b 스타일 공유: {m['score']:.4f}  (함께 묶인 구역 {m['shared']} / (정답 문단 {m['zones']} + 구역 밖 문단 "
                  f"{m['out_of_zone']}), 묶음 정답 {m['gt_groups']} · 예측 {m['pred_groups']})")
        m = res["M5"]
        if m is None:
            print("M5 위치 일치: 해당 없음")
        else:
            print(f"M5 위치 일치: {m['score']:.4f}  (IoU 합 {m['iou_sum']} / (정답 구역 {m['zones']} + 구역 밖 "
                  f"{m['out_of_zone']}), 선 제외)")
            for row in d["M5"]:
                if row["iou"] < 0.999:
                    print(f"    g:{row['gt']} ({row['kind']}) ← {['p:' + p for p in row['pred']]}  IoU {row['iou']}")
        m = res["M7"]
        if m is None:
            print("M7 비텍스트 일치: 해당 없음 (정답 개체 없음)")
        else:
            print(f"M7 비텍스트 일치: {m['score']:.4f}  (합 {m['sum']} / (정답 개체 {m['objects']} + 구역 밖 {m['out_of_zone']}), "
                  f"선 τ = {m['tau_mm']}mm)")
            for row in d["M7"]:
                if row["score"] < 0.999:
                    extra = ", ".join(f"{k} {row[k]}" for k in ("iou", "content", "dist_mm", "note") if k in row)
                    print(f"    g:{row['gt']} ({row['kind']}) ← {('p:' + row['pred']) if 'pred' in row else '-'}  "
                          f"점수 {row['score']}" + (f"  ({extra})" if extra else ""))
    print(f"→ {args.out}")


if __name__ == "__main__":
    main()
