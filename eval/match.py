"""정답 구역 ↔ 예측 요소 짝짓기 (2026-11-27 글자 우선 방식으로 변경)

LLM이 만든 문서는 글자는 정확하지만 위치가 조금씩 밀리는 일이 많아, 겹침(IoU)으로 짝지으면
위치 오차가 이웃 구역과의 엇갈림으로 번져 글자·구조·스타일 점수까지 깎는다.
그래서 내용으로 짝짓고, 위치 오차는 M5·M6·M7(IoU)에서만 감점되게 한다.

두 zones.json의 쪽 번호는 같은 평가 쪽 순서여야 한다 (page_1 = 첫 번째 평가 쪽).

규칙 (먼저 정해진 것이 우선):
  1. 글자 요소 (문단, 수식): 정답(평가 쪽에 보이는 것)과 예측의 글자를 각각 문서 순서대로 이어 붙여
     순서를 지키며 한 번에 맞댄다 (difflib, 문단은 공백 뺀 글자, 수식은 VisualString 토큰).
     예측 요소마다 맞대어진 글자가 자기 글자의 절반 이상이면, 가장 많이 맞대어진 정답 요소에 배정
     - 순서를 지키므로 반복되는 글자("기간", "①")도 앞뒤 맥락으로 구별되고, 구역마다 좋은 상대를 골라
       가는 점수 부풀림이 없다
     - 쪽을 넘쳐 보이지 않는 예측 요소도 맞대기에 넣는다 (짝이 있으면 배정, 없으면 invisible)
  2. 개체·그릇 (표, 칸, 글상자, 머리말·꼬리말, 각주 등):
     a. 안에 든 글자 요소의 짝을 따라감: 예측 그릇 안 글자 요소들이 배정된 정답 요소의, 같은 종류
        가장 가까운 정답 조상에 글자 수만큼 표를 주고 가장 많은 곳에 배정
     b. 글자 없는 칸: 짝지어진 표 안에서 같은 (행, 열) 주소의 칸
     c. 나머지 (그림, 선, 빈 도형, 글자 없는 문단 등): 같은 종류끼리 중심 거리로 1:1 짝짓기 (헝가리안),
        거리가 --max-dist(기본 70mm) 넘거나 같은 쪽이 아니면 짝 없음
  3. 짝이 없는 예측 요소: 평가 쪽에 보이면 구역 밖(환각, 분모에 들어감), 안 보이면 invisible(제외)
  4. 한 정답 구역에 예측 요소 여러 개가 배정될 수 있다 (나눠 쓴 문단 등)

사용법:
    python match.py 정답.hwpx gt_zones폴더 예측.hwpx pred_zones폴더 -o match.json
    python match.py 정답.hwpx gt_zones폴더 예측.hwpx pred_zones폴더 -o match.json --png pred_zones폴더
        → page_k.png에 정답 상자(회색)와 예측 상자(초록 = 배정, 빨강 = 구역 밖)를 그린 match_page_k.png
    python match.py ... --iou       # 예전 IoU 방식 (비교용)
    (zones 폴더 = zonemap.py 출력: zones.json, equations.json)

match.json:
    {"rule": ..., "assign": {정답 eid: [예측 eid, ...]},       # 모든 정답 구역 (빈 목록 포함)
     "pred": {예측 eid: {"gt": 정답 eid 또는 null, "by": text|contents|addr|dist, "iou": 0.93}},
     "out_of_zone": [예측 eid, ...], "invisible": [예측 eid, ...],
     "unmatched_gt": [아무것도 배정되지 않은 정답 eid, ...]}
"""
import argparse
import difflib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def load_zones(path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))["zones"]


def _area(b):
    return max(0, b[2] - b[0]) * max(0, b[3] - b[1])


def _inter(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0


def zone_area(z) -> int:
    return sum(_area(p["bbox_px"]) for p in z["parts"])


def overlap(za, zb):
    """두 구역의 (겹친 넓이, IoU). 같은 쪽의 상자끼리만 겹침을 셈"""
    inter = sum(_inter(a["bbox_px"], b["bbox_px"])
                for a in za["parts"] for b in zb["parts"] if a["page"] == b["page"])
    union = zone_area(za) + zone_area(zb) - inter
    return inter, (inter / union if union > 0 else 0.0)


CONTAINER_KINDS = {"textbox", "rect", "ellipse", "cell", "header", "footer", "footnote", "endnote"}


def _center_dist(za, zb):
    """같은 쪽 상자끼리의 중심 거리 중 가장 짧은 것 (같은 쪽이 없으면 무한대)"""
    best = float("inf")
    for a in za["parts"]:
        for b in zb["parts"]:
            if a["page"] == b["page"]:
                ax, ay = (a["bbox_px"][0] + a["bbox_px"][2]) / 2, (a["bbox_px"][1] + a["bbox_px"][3]) / 2
                bx, by = (b["bbox_px"][0] + b["bbox_px"][2]) / 2, (b["bbox_px"][1] + b["bbox_px"][3]) / 2
                best = min(best, ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5)
    return best


def into_container(gt: dict, pz: dict, ge: str):
    """그릇 안으로 다시 배정 (규칙 B, 2026-11-17)
    예측 요소가 그릇(글상자·칸 등) 구역에 배정됐는데 종류가 그릇과 다르면,
    그 그릇 바로 안에 있는 같은 종류 정답 구역 중 IoU가 가장 큰 것(겹치지 않으면 중심이 가장 가까운 것)으로 옮긴다.
    예: 글상자를 일반 문단으로 만든 경우 → 글상자 안 문단 구역으로 (M1은 글자만, 종류 차이는 M3에서)"""
    g = gt[ge]
    if g["kind"] not in CONTAINER_KINDS or pz["kind"] == g["kind"]:
        return None
    kids = [c for c, cz in gt.items() if cz["parent"] == ge and cz["kind"] == pz["kind"] and cz["parts"]]
    if not kids:
        return None
    return max(kids, key=lambda c: (overlap(pz, gt[c])[1], -_center_dist(pz, gt[c])))


def match_iou(gt: dict, pred: dict, min_iou: float = 0.0) -> dict:
    """예전 방식 (2026-11-27까지): 예측 요소마다 IoU 최대 정답 구역에 배정. 비교용으로만 남김"""
    assign = {g: [] for g in gt}
    pred_out, out_of_zone, invisible = {}, [], []
    for pe, pz in pred.items():
        if not pz["parts"]:
            invisible.append(pe)
            continue
        best = None                                  # (iou, 종류 같음, -넓이, 정답 eid)
        for ge, gz in gt.items():
            if not gz["parts"]:
                continue
            inter, iou = overlap(pz, gz)
            if inter > 0:
                # IoU가 같으면 종류가 같은 구역, 그다음 더 작은 구역 (예: 칸 하나짜리 표는 표와 칸 구역이 똑같음)
                key = (round(iou, 9), pz["kind"] == gz["kind"], -zone_area(gz), ge)
                if best is None or key[:3] > best[:3]:
                    best = key
        if best is None or best[0] <= min_iou:
            pred_out[pe] = {"gt": None, "iou": round(best[0], 4) if best else 0.0}
            out_of_zone.append(pe)
        else:
            ge = best[3]
            moved = into_container(gt, pz, ge)
            if moved:
                pred_out[pe] = {"gt": moved, "iou": round(overlap(pz, gt[moved])[1], 4), "via": ge}
                ge = moved
            else:
                pred_out[pe] = {"gt": ge, "iou": round(best[0], 4)}
            assign[ge].append(pe)
    return {
        "rule": (f"IoU 최대 구역에 배정 (같으면 작은 구역), IoU <= {min_iou}이면 구역 밖. "
                 "그릇 구역에 다른 종류가 배정되면 그릇 안 같은 종류 구역으로 옮김 (via = 처음 배정된 그릇)"),
        "assign": assign,
        "pred": pred_out,
        "out_of_zone": out_of_zone,
        "invisible": invisible,
        "unmatched_gt": [g for g, ps in assign.items() if not ps and gt[g]["parts"]],
    }



# ------------------------------------------------------------------ 글자 우선 짝짓기 (2026-11-27)

TEXT_KINDS = {"paragraph", "equation"}
BOX_KINDS = CONTAINER_KINDS | {"table"}   # 2-a 안 글자로 따라가는 종류 (앵커 문단은 제외)
MAX_DIST_MM = 70.0          # 2-c 거리 짝짓기 상한 (A4 높이의 약 1/4)
MIN_TEXT_SHARE = 0.5        # 1. 예측 글자의 이 비율 이상이 맞대어져야 짝


def _units(els, zones, eq_dir, visible_only):
    """글자 요소 → {eid: 맞댈 단위 목록}. 문단 = 공백 뺀 글자, 수식 = VisualString 토큰"""
    from equations import link, load_equations, tokenize
    vis = lambda e: e.eid in zones and (zones[e.eid]["parts"] or not visible_only)
    eq_vis = {}
    f = Path(eq_dir) / "equations.json" if eq_dir else None
    if f and f.is_file():
        eq_vis = {eid: q["visual"] for eid, q in link(els, load_equations(f)).items()}
    para, eq = {}, {}
    for e in els:
        if not vis(e):
            continue
        if e.kind == "paragraph":
            para[e.eid] = list(re.sub(r"\s", "", e.text or ""))
        elif e.kind == "equation":
            eq[e.eid] = tokenize(eq_vis[e.eid]) if e.eid in eq_vis else tokenize(e.script or "")
    return para, eq


def _align(gt_units: dict, pred_units: dict) -> dict:
    """문서 순서를 지키며 한 번에 맞대고, 예측 요소별 {정답 eid: 맞대어진 단위 수}"""
    a, a_own, b, b_own = [], [], [], []
    for eid, us in gt_units.items():
        a += us
        a_own += [eid] * len(us)
    for eid, us in pred_units.items():
        b += us
        b_own += [eid] * len(us)
    votes = {}
    for blk in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
        for k in range(blk.size):
            v = votes.setdefault(b_own[blk.b + k], {})
            g = a_own[blk.a + k]
            v[g] = v.get(g, 0) + 1
    return votes


def _center(z):
    """첫 쪽의 (쪽, 중심 x, 중심 y) 목록"""
    return [(p["page"], (p["bbox_px"][0] + p["bbox_px"][2]) / 2, (p["bbox_px"][1] + p["bbox_px"][3]) / 2)
            for p in z["parts"]]


def _dist(za, zb):
    best = float("inf")
    for pa, ax, ay in _center(za):
        for pb, bx, by in _center(zb):
            if pa == pb:
                best = min(best, ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5)
    return best


def _pairs_by_distance(gs: list, ps: list, gt: dict, pred: dict, cap_px: float):
    """같은 종류끼리 중심 거리 1:1 짝짓기. 거리가 같으면 문서 순서가 가까운 쪽 (자기 확인에서 자기 자신과)"""
    if not gs or not ps:
        return []
    big = cap_px * 10 + 1
    cost = [[min(_dist(gt[g], pred[p]), big) + 1e-6 * abs(i - j) for j, p in enumerate(ps)]
            for i, g in enumerate(gs)]
    try:
        from scipy.optimize import linear_sum_assignment
        import numpy as np
        rows, cols = linear_sum_assignment(np.array(cost))
        pairs = list(zip(rows, cols))
    except ImportError:                                  # scipy가 없으면 가까운 것부터 차례로 (근사)
        cells = sorted((cost[i][j], i, j) for i in range(len(gs)) for j in range(len(ps)))
        used_i, used_j, pairs = set(), set(), []
        for _, i, j in cells:
            if i not in used_i and j not in used_j:
                used_i.add(i); used_j.add(j); pairs.append((i, j))
    return [(gs[i], ps[j]) for i, j in pairs if cost[i][j] <= cap_px]


def match(gt: dict, pred: dict, gt_els: list, pred_els: list, gt_dir=None, pred_dir=None,
          dpi: int = 300, max_dist_mm: float = MAX_DIST_MM) -> dict:
    """gt, pred: zones.json의 zones / gt_els, pred_els: hwpx_parse 요소 목록 / *_dir: equations.json 폴더"""
    g_vis = lambda g: g in gt and gt[g]["parts"]
    g_par = {e.eid: e.parent for e in gt_els}
    p_par = {e.eid: e.parent for e in pred_els}
    g_kind = {e.eid: e.kind for e in gt_els}
    p_kind = {e.eid: e.kind for e in pred_els}
    g_geom = {e.eid: e.geom for e in gt_els}
    p_geom = {e.eid: e.geom for e in pred_els}
    out = {}                                             # 예측 eid → (정답 eid, 방법)

    # 1. 글자 요소: 문단은 글자, 수식은 토큰으로 따로 맞댐
    g_para, g_eq = _units(gt_els, gt, gt_dir, visible_only=True)
    p_para, p_eq = _units(pred_els, pred, pred_dir, visible_only=False)
    weight = {}                                          # 예측 글자 요소 → 맞대어진 단위 수 (2-a 표 가중치)
    for g_u, p_u in ((g_para, p_para), (g_eq, p_eq)):
        votes = _align({k: v for k, v in g_u.items() if v}, {k: v for k, v in p_u.items() if v})
        g_order = {k: i for i, k in enumerate(g_u)}
        for pe, v in votes.items():
            n = sum(v.values())
            if n >= MIN_TEXT_SHARE * len(p_u[pe]):
                out[pe] = (max(v, key=lambda g: (v[g], -g_order[g])), "text")
                weight[pe] = n

    # 2-a. 그릇·표: 안에 든 글자 요소의 짝을 따라감
    def g_ancestor(g, kind):
        g = g_par.get(g)
        while g is not None and g_kind.get(g) != kind:
            g = g_par.get(g)
        return g
    box_votes = {}
    for pe, (ge, _) in list(out.items()):
        a = p_par.get(pe)
        while a is not None:
            ga = g_ancestor(ge, p_kind.get(a)) if p_kind.get(a) in BOX_KINDS else None
            if ga is not None and g_vis(ga):
                v = box_votes.setdefault(a, {})
                v[ga] = v.get(ga, 0) + weight[pe]
            a = p_par.get(a)
    for pa, v in box_votes.items():
        if pa in pred and pa not in out:
            out[pa] = (max(v, key=lambda g: (v[g], g)), "contents")

    # 2-b. 글자 없는 칸: 짝지어진 표 안의 같은 (행, 열) 칸
    g_cells = {}
    for e in gt_els:
        if e.kind == "cell" and g_vis(e.eid) and "row" in e.geom:
            g_cells[(e.parent, e.geom["row"], e.geom["col"])] = e.eid
    for e in pred_els:
        if e.kind == "cell" and e.eid in pred and e.eid not in out and "row" in e.geom:
            t = out.get(e.parent)
            g = g_cells.get((t[0], e.geom["row"], e.geom["col"])) if t else None
            if g:
                out[e.eid] = (g, "addr")

    # 2-c. 나머지: 같은 종류끼리 중심 거리 1:1. 글자 요소는 글자가 없는 것만 (글자가 있는데 1에서
    #      짝을 못 찾은 요소를 위치로 다시 짝짓지 않음 → 환각이 짝으로 숨지 않게)
    taken = {g for g, _ in out.values()}
    g_units, p_units = {**g_para, **g_eq}, {**p_para, **p_eq}
    cap_px = max_dist_mm / 25.4 * dpi
    kinds = {z["kind"] for z in pred.values()}
    for kind in sorted(kinds):
        gs = [e.eid for e in gt_els if e.kind == kind and g_vis(e.eid) and e.eid not in taken
              and not g_units.get(e.eid)]
        ps = [e.eid for e in pred_els if e.kind == kind and e.eid in pred and pred[e.eid]["parts"]
              and e.eid not in out and not p_units.get(e.eid)]
        for g, p in _pairs_by_distance(gs, ps, gt, pred, cap_px):
            out[p] = (g, "dist")

    # 정리
    assign = {g: [] for g in gt}
    pred_out, out_of_zone, invisible = {}, [], []
    for pe, pz in pred.items():
        if pe in out:
            ge, by = out[pe]
            assign[ge].append(pe)
            pred_out[pe] = {"gt": ge, "by": by, "iou": round(overlap(pz, gt[ge])[1], 4)}
        elif pz["parts"]:
            out_of_zone.append(pe)
            pred_out[pe] = {"gt": None, "by": None, "iou": 0.0}
        else:
            invisible.append(pe)
    order = {e.eid: i for i, e in enumerate(pred_els)}
    for g in assign:
        assign[g].sort(key=lambda p: order.get(p, 0))
    return {
        "rule": (f"글자 우선: 1) 문단·수식을 문서 순서대로 맞대어 {MIN_TEXT_SHARE:.0%} 이상이면 짝 "
                 f"2) 그릇·표는 안 글자의 짝을 따라감, 빈 칸은 (행, 열), 나머지는 같은 종류 중심 거리 "
                 f"{max_dist_mm}mm 이내 1:1. 짝 없으면 보이면 구역 밖, 안 보이면 invisible"),
        "assign": assign,
        "pred": pred_out,
        "out_of_zone": out_of_zone,
        "invisible": invisible,
        "unmatched_gt": [g for g, ps in assign.items() if not ps and gt[g]["parts"]],
    }


def match_dirs(gt_hwpx, gt_dir, pred_hwpx, pred_dir, **kw) -> dict:
    """HWPX와 zones 폴더로 바로 짝짓기 (zones.json의 dpi 사용)"""
    from hwpx_parse import parse_hwpx
    info = json.loads((Path(gt_dir) / "zones.json").read_text(encoding="utf-8"))
    return match(info["zones"], load_zones(Path(pred_dir) / "zones.json"), parse_hwpx(gt_hwpx),
                 parse_hwpx(pred_hwpx), gt_dir, pred_dir, dpi=info.get("dpi", 300), **kw)


def draw(gt: dict, pred: dict, result: dict, png_dir: Path):
    from PIL import Image, ImageDraw
    for png in sorted(png_dir.glob("page_*.png"), key=lambda p: int(p.stem.split("_")[1])):
        k = int(png.stem.split("_")[1])
        im = Image.open(png).convert("RGB")
        dr = ImageDraw.Draw(im)
        for ge, gz in gt.items():
            for p in gz["parts"]:
                if p["page"] == k:
                    dr.rectangle(p["bbox_px"], outline=(150, 150, 150), width=3)
                    dr.text((p["bbox_px"][0] + 4, p["bbox_px"][3] + 2), f"g:{ge}", fill=(120, 120, 120))
        for pe, pz in pred.items():
            info = result["pred"].get(pe)
            if info is None:
                continue
            col = (0, 170, 0) if info["gt"] else (230, 0, 0)
            # 그림 글꼴에 한글·화살표가 없어 영문으로 표시
            label = (f"p:{pe}->g:{info['gt']} {info.get('by') or ''} {info['iou']:.2f}" if info["gt"]
                     else f"p:{pe} OUT")
            for p in pz["parts"]:
                if p["page"] == k:
                    dr.rectangle(p["bbox_px"], outline=col, width=5)
                    dr.text((p["bbox_px"][0] + 4, p["bbox_px"][1] - 26), label, fill=col)
        im.save(png_dir / f"match_page_{k}.png")


def main():
    ap = argparse.ArgumentParser(description="정답 구역 ↔ 예측 요소 짝짓기 (글자 우선)")
    ap.add_argument("gt_hwpx")
    ap.add_argument("gt_dir", help="정답 zones 폴더 (zones.json, equations.json)")
    ap.add_argument("pred_hwpx")
    ap.add_argument("pred_dir", help="예측 zones 폴더")
    ap.add_argument("-o", "--out", default="match.json")
    ap.add_argument("--max-dist", type=float, default=MAX_DIST_MM, help="2-c 거리 짝짓기 상한 (mm)")
    ap.add_argument("--iou", action="store_true", help="예전 IoU 방식으로 (비교용)")
    ap.add_argument("--png", help="확인용 그림을 그릴 예측 PNG 폴더 (page_k.png)")
    args = ap.parse_args()

    gt, pred = load_zones(Path(args.gt_dir) / "zones.json"), load_zones(Path(args.pred_dir) / "zones.json")
    r = (match_iou(gt, pred) if args.iou else
         match_dirs(args.gt_hwpx, args.gt_dir, args.pred_hwpx, args.pred_dir, max_dist_mm=args.max_dist))
    Path(args.out).write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"정답 구역 {len(gt)}개, 예측 요소 {len(pred)}개\n")
    # 번호는 문서마다 따로 매겨지므로 정답은 g:, 예측은 p:를 붙여 표시
    print(f"{'정답':8} {'종류':10} ← 예측 (종류, 방법, IoU)")
    for ge, ps in r["assign"].items():
        if not gt[ge]["parts"] and not ps:
            continue
        got = ", ".join(f"p:{p} ({pred[p]['kind']}, {r['pred'][p].get('by') or r['pred'][p].get('via') or 'iou'}, "
                        f"{r['pred'][p]['iou']:.2f})" for p in ps) or "-"
        print(f"g:{ge:6} {gt[ge]['kind']:10} ← {got}")
    out = [f"p:{p} ({pred[p]['kind']})" for p in r["out_of_zone"]]
    print(f"\n구역 밖 예측 요소: {len(out)}개 {out}")
    inv = [f"p:{p}" for p in r["invisible"]]
    print(f"평가 쪽에 안 보이는 예측 요소: {len(inv)}개 {inv[:10]}{' ...' if len(inv) > 10 else ''}")
    print(f"배정이 없는 정답 구역: {len(r['unmatched_gt'])}개 {[f'g:{g}' for g in r['unmatched_gt']]}")
    if args.png:
        draw(gt, pred, r, Path(args.png))
        print(f"확인용 그림 → {Path(args.png) / 'match_page_k.png'}")
    print(f"→ {args.out}")


if __name__ == "__main__":
    main()
