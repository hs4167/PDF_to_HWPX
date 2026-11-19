"""정답 구역 ↔ 예측 요소 짝짓기

정답과 예측을 각각 색칠 렌더링해 얻은 zones.json 두 개를 비교한다.
두 zones.json의 쪽 번호는 같은 평가 쪽 순서여야 한다 (page_1 = 첫 번째 평가 쪽).
  - 정답: render.py ... --pages 16 17 로 평가 쪽만 렌더링
  - 예측: 입력 PDF가 평가 쪽만 담고 있으므로 예측 문서를 그대로 렌더링

규칙:
  1. 예측 요소마다, 정답 구역과의 IoU(겹친 넓이 / 합친 넓이)를 구해 가장 큰 구역에 배정
     - IoU가 같으면 종류가 같은 구역 (예: 칸 하나짜리 표는 표 구역과 칸 구역이 똑같음), 그다음 더 작은 구역
     - 겹침은 같은 쪽의 상자끼리만 계산, 여러 쪽에 걸친 요소는 쪽별 상자를 모두 합산
  2. 어떤 정답 구역과도 겹치지 않으면(IoU ≤ --min-iou, 기본 0) → 구역 밖 (환각 요소)
  3. 평가 쪽에 그려지지 않은 예측 요소(구역 없음)는 짝짓기에서 제외 (invisible로 기록)
  4. 그릇 안으로 다시 배정: 1에서 글상자·표 칸 같은 그릇 구역에 배정됐는데 예측 요소의 종류가 그릇과 다르면,
     그 그릇 바로 안의 같은 종류 정답 구역(IoU 최대, 안 겹치면 중심이 가장 가까운 것)으로 옮김
     (예: 글상자를 일반 문단으로 만들면 글상자 안 문단 구역으로 → 글자는 M1에서 정상 비교, 종류 차이는 M3에서)
  5. 한 정답 구역에 예측 요소 여러 개가 배정될 수 있고, 아무것도 배정되지 않을 수도 있음

사용법:
    python match.py gt_color/zones.json pred_color/zones.json -o match.json
    python match.py gt_color/zones.json pred_color/zones.json -o match.json --png pred_color
        → --png 폴더의 page_k.png에 정답 상자(회색)와 예측 상자(초록 = 배정, 빨강 = 구역 밖)를 그린
          match_page_k.png 저장

match.json:
    {"rule": ..., "assign": {정답 eid: [예측 eid, ...]},       # 모든 정답 구역 (빈 목록 포함)
     "pred": {예측 eid: {"gt": 정답 eid 또는 null, "iou": 0.93}},
     "out_of_zone": [예측 eid, ...], "invisible": [예측 eid, ...],
     "unmatched_gt": [아무것도 배정되지 않은 정답 eid, ...]}
"""
import argparse
import json
from pathlib import Path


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


def match(gt: dict, pred: dict, min_iou: float = 0.0) -> dict:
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
            label = f"p:{pe}->g:{info['gt']} {info['iou']:.2f}" if info["gt"] else f"p:{pe} OUT"
            for p in pz["parts"]:
                if p["page"] == k:
                    dr.rectangle(p["bbox_px"], outline=col, width=5)
                    dr.text((p["bbox_px"][0] + 4, p["bbox_px"][1] - 26), label, fill=col)
        im.save(png_dir / f"match_page_{k}.png")


def main():
    ap = argparse.ArgumentParser(description="정답 구역 ↔ 예측 요소 짝짓기")
    ap.add_argument("gt_zones")
    ap.add_argument("pred_zones")
    ap.add_argument("-o", "--out", default="match.json")
    ap.add_argument("--min-iou", type=float, default=0.0)
    ap.add_argument("--png", help="확인용 그림을 그릴 예측 PNG 폴더 (page_k.png)")
    args = ap.parse_args()

    gt, pred = load_zones(args.gt_zones), load_zones(args.pred_zones)
    r = match(gt, pred, args.min_iou)
    Path(args.out).write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"정답 구역 {len(gt)}개, 예측 요소 {len(pred)}개\n")
    # 번호는 문서마다 따로 매겨지므로 정답은 g:, 예측은 p:를 붙여 표시
    print(f"{'정답':8} {'종류':10} ← 예측 (종류, IoU)")
    for ge, ps in r["assign"].items():
        got = ", ".join(f"p:{p} ({pred[p]['kind']}, {r['pred'][p]['iou']:.2f}"
                        + (f", g:{r['pred'][p]['via']}에서 옮김" if r['pred'][p].get('via') else "") + ")"
                        for p in ps) or "-"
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
