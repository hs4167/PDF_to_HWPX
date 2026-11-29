"""M6 편집 반응 일치도 = M5(문장을 넣은 정답, 같은 자리에 문장을 넣은 예측)

편집: 첫 본문 문단 끝에 문장 한 줄을 덧붙이고, 그 문단의 linesegarray를 비워 한글이 줄 배치를
다시 계산하게 한다 (hwpx xml rule 3.7). 한글 자동화로 타이핑하지 않고 XML만 고친다.

- 정답의 "첫 본문 문단" = 평가 쪽에 보이는 본문(그릇 밖) 문단 중 문서 순서로 첫 번째
  (본문 문단이 없는 문서는 보이는 문단 중 첫 번째, 예: 모든 글이 표 안에 있는 이력서)
- 예측의 같은 자리 = 그 정답 구역에 배정된 예측 문단 (없으면 M6 = 0)
- 문장을 넣으면 내용이 다음 쪽으로 밀릴 수 있으므로, 정답은 평가 쪽 + 바로 다음 쪽까지 렌더링하고
  예측은 전체를 렌더링한다 (예측 k번째 쪽 ↔ 정답 k번째 렌더링 쪽)

사용법 (scripts 폴더에서, 한글 필요):
    python m6.py test_metrics.hwpx tm\\gt test_metrics_pred.hwpx tm\\pred tm\\m6
결과: tm\\m6\\gt_edit, tm\\m6\\pred_edit (zonemap 결과), tm\\m6\\m6.json
"""
import argparse
import json
import sys
import zipfile
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from colorize import dump, xml_decl                # noqa: E402
from hwpx_parse import NS, local, parse_hwpx, parse_roots, section_names   # noqa: E402
from match import load_zones, match                # noqa: E402

SENTENCE = (" 이 문장은 편집 반응을 확인하기 위해 문단 끝에 덧붙인 것으로, "
            "본문 폭을 넘겨 한 줄 정도가 되도록 충분히 길게 쓴 문장입니다.")
HP = "{%s}" % NS["hp"]


def insert_sentence(src: Path, eid: str, dst: Path, sentence: str = SENTENCE):
    """eid 문단 끝에 문장을 덧붙이고 그 문단의 linesegarray를 비운 HWPX를 만든다"""
    with zipfile.ZipFile(src) as z:
        infos = z.infolist()
        files = {i.filename: z.read(i.filename) for i in infos}
        names = section_names(z)
    raws = [files[n] for n in names]
    roots = [etree.fromstring(r) for r in raws]
    pr = parse_roots(roots)
    p = pr.nodes.get(eid)
    if p is None or local(p.tag) != "p":
        raise ValueError(f"{eid}는 문단이 아님")
    runs = [r for r in p if local(r.tag) == "run"]
    ts = [t for r in runs for t in r if local(t.tag) == "t"]
    if ts:
        t = ts[-1]
        if len(t):                                   # <hp:t>글자<hp:lineBreak/>글자</hp:t> → 마지막 자식 뒤에
            t[-1].tail = (t[-1].tail or "") + sentence
        else:
            t.text = (t.text or "") + sentence
    else:                                            # 글자 칸이 없으면 마지막 run 모양으로 새로 만듦
        run = etree.SubElement(p, HP + "run")
        if runs:
            run.set("charPrIDRef", runs[-1].get("charPrIDRef", "0"))
        etree.SubElement(run, HP + "t").text = sentence.strip()
        lsa = p.find(HP + "linesegarray")            # linesegarray는 문단 맨 끝에 있어야 함
        if lsa is not None:
            p.remove(lsa)
            p.append(lsa)
    lsa = p.find(HP + "linesegarray")
    if lsa is not None:
        for c in list(lsa):
            lsa.remove(c)
    out = dict(files)
    for n, r, root in zip(names, raws, roots):
        out[n] = dump(root, xml_decl(r))
    dst.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dst, "w") as zf:
        zf.writestr("mimetype", out["mimetype"], compress_type=zipfile.ZIP_STORED)
        for i in infos:
            if i.filename != "mimetype":
                zf.writestr(i.filename, out[i.filename], compress_type=i.compress_type)
    return dst


def first_body_paragraph(zones: dict, els: list):
    """평가 쪽에 보이는 본문(그릇 밖) 문단 중 문서 순서로 첫 번째 (eid).
    본문 문단이 없으면(이력서처럼 모든 글이 표 안에 있는 문서) 보이는 문단 중 첫 번째"""
    vis = [e for e in els if e.kind == "paragraph" and zones.get(e.eid) and zones[e.eid]["parts"]]
    top = [e for e in vis if e.parent is None]
    return (top or vis)[0].eid if (top or vis) else None


def run_m6(hwp, gt_hwpx, gt_dir, pred_hwpx, pred_dir, work: Path, gt_edit_dir=None, pred_is_gt=False):
    """M6 계산. gt_edit_dir를 주면 그 폴더의 편집된 정답 구역을 다시 쓴다 (문서마다 한 번만 만들면 됨)
    pred_is_gt: 정답 자신을 예측으로 쓰는 자기 확인 (예측도 정답과 같은 쪽만 렌더링)"""
    from metrics import m5
    from zonemap import zonemap
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz

    gt_hwpx, pred_hwpx = Path(gt_hwpx), Path(pred_hwpx)
    gt_zones, pred_zones = load_zones(Path(gt_dir) / "zones.json"), load_zones(Path(pred_dir) / "zones.json")
    gt_els = parse_hwpx(gt_hwpx)
    target = first_body_paragraph(gt_zones, gt_els)
    if target is None:
        return {"score": None, "reason": "평가 쪽에 본문 문단 없음 → 해당 없음"}
    pred_els = parse_hwpx(pred_hwpx)
    r = match(gt_zones, pred_zones, gt_els, pred_els, gt_dir, pred_dir)
    pred_order = {e.eid: i for i, e in enumerate(pred_els)}
    cands = sorted((p for p in r["assign"][target] if pred_zones[p]["kind"] == "paragraph"), key=pred_order.get)
    if not cands:
        return {"score": 0.0, "gt_target": target, "reason": "그 정답 문단에 배정된 예측 문단 없음"}
    p_target = cands[0]

    # 정답: 평가 쪽 + 다음 쪽까지 (문장 때문에 밀린 내용도 보이게)
    gt_info = json.loads((Path(gt_dir) / "zones.json").read_text(encoding="utf-8"))
    pages = gt_info.get("pages")
    gt_edit_dir = Path(gt_edit_dir) if gt_edit_dir else work / "gt_edit"
    with fitz.open(Path(gt_dir) / "full.pdf") as d:
        n_pages = d.page_count
    pages = pages or list(range(1, n_pages + 1))
    ext = pages + [pages[-1] + 1]          # 편집으로 밀려 생긴 다음 쪽까지 (편집본에 없으면 건너뜀)
    if not (gt_edit_dir / "zones.json").is_file():
        gt_ed = insert_sentence(gt_hwpx, target, gt_edit_dir / "edited.hwpx")
        zonemap(hwp, gt_ed, gt_edit_dir, ext)
    pred_ed_dir = work / "pred_edit"
    pred_ed = insert_sentence(pred_hwpx, p_target, pred_ed_dir / "edited.hwpx")
    zonemap(hwp, pred_ed, pred_ed_dir, ext if pred_is_gt else None)

    gz, pz = load_zones(gt_edit_dir / "zones.json"), load_zones(pred_ed_dir / "zones.json")
    score, rows = m5(gz, pz, match(gz, pz, parse_hwpx(gt_edit_dir / "edited.hwpx"), parse_hwpx(pred_ed),
                                   gt_edit_dir, pred_ed_dir))
    res = {"score": None if score is None else score["score"], "gt_target": target, "pred_target": p_target,
           "m5_after_edit": score}
    (work / "m6.json").write_text(json.dumps({**res, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    return res


def main():
    ap = argparse.ArgumentParser(description="M6 편집 반응 일치도")
    ap.add_argument("gt_hwpx")
    ap.add_argument("gt_dir")
    ap.add_argument("pred_hwpx")
    ap.add_argument("pred_dir")
    ap.add_argument("work", help="편집본과 결과를 둘 폴더")
    ap.add_argument("--module-name", default="FilePathCheckerModule")
    args = ap.parse_args()
    from render import Hangul
    hwp = Hangul(args.module_name)
    try:
        res = run_m6(hwp, args.gt_hwpx, args.gt_dir, args.pred_hwpx, args.pred_dir, Path(args.work).resolve())
    finally:
        hwp.quit()
    print(f"M6 편집 반응 일치도: {res['score']}  (정답 g:{res.get('gt_target')}, 예측 p:{res.get('pred_target')})"
          + (f"  {res['reason']}" if res.get("reason") else ""))


if __name__ == "__main__":
    main()
