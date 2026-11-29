"""실험 결과 일괄 평가: 예측 HWPX 폴더 → 문서별 M0~M7 + Overall → results/{실험 이름}/

사용법 (scripts 폴더에서, 한글 필요):
    python run_eval.py --exp baseline_0 --pred ..\\results\\baseline_0\\pred --split dev
    python run_eval.py --exp selfcheck --pred GT --only exam_1 resume_0   # 정답 vs 정답 → 모두 1이어야 함
    --split dev | test | all   (기본 dev)
    --no-m6                    M6(문장 넣고 다시 렌더링) 건너뛰기 (빠른 확인용)
    --tau 5                    선 허용 거리 τ (mm, 임시값)

예측 폴더: {문서}.hwpx (예: exam_1.hwpx). 파일이 없거나 한글에서 안 열리면 그 문서는 M0 = 0

정답 쪽은 처음 한 번만 만들고 다시 쓴다 (data/gt/{문서}/zones, data/gt/{문서}/m6_edit)

결과 (results/{실험 이름}/):
    scores.csv        문서별 점수 (해당 없는 지표는 빈칸)
    summary.json      지표별 평균(해당 없는 문서 제외), 유형별 평균, M0 통과율, Overall 평균
    meta.json         실행 정보 (날짜, 한글 버전, DPI, τ, 예측 폴더, 문서 목록)
    docs/{문서}.json  문서별 세부 결과 (짝짓기, 구역별 점수)
    work/{문서}/      예측 렌더링·구역, M6 편집본

Overall (Plan 4.3) = M0 × 평균(내용, 계층, 스타일, 배치)
    내용 = 평균(M1, M2), 계층 = M3, 스타일 = 평균(M4-a, M4-b), 배치 = 평균(M5, M6, M7)
    해당 없는 지표는 빼고 평균, 구성 요소의 지표가 모두 해당 없으면 그 구성 요소도 뺌
"""
import argparse
import csv
import json
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from metrics import OBJECT_KINDS, TAU_MM, evaluate     # noqa: E402
from match import load_zones, draw                     # noqa: E402

METRICS = ["M0", "M1", "M2", "M3", "M4a", "M4b", "M5", "M6", "M7"]
GROUPS = {"내용": ["M1", "M2"], "계층": ["M3"], "스타일": ["M4a", "M4b"], "배치": ["M5", "M6", "M7"]}


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def overall(s: dict):
    comps = {g: _mean([s.get(m) for m in ms]) for g, ms in GROUPS.items()}
    v = _mean(comps.values())
    return (None if v is None else s["M0"] * v), comps


def applicable(gt_zones: dict) -> set:
    """정답 기준으로 해당 없는 지표 (평가 쪽에 그 요소가 없음)"""
    vis = [z for z in gt_zones.values() if z["parts"]]
    na = set()
    if not any(z["kind"] == "equation" for z in vis):
        na.add("M2")
    if not any(z["kind"] in OBJECT_KINDS for z in vis):
        na.add("M7")
    if not any(z["kind"] == "paragraph" for z in vis):
        na |= {"M1", "M4a", "M4b", "M6"}
    return na


def main():
    ap = argparse.ArgumentParser(description="실험 결과 일괄 평가")
    ap.add_argument("--exp", required=True, help="실험 이름 (results 아래 폴더 이름)")
    ap.add_argument("--pred", required=True,
                    help="예측 HWPX 폴더 ({문서}.hwpx). GT를 주면 정답 자신을 예측으로 써서 모든 지표가 1인지 확인")
    ap.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    ap.add_argument("--only", nargs="*", help="이 문서들만")
    ap.add_argument("--data", default=str(Path(__file__).resolve().parent.parent / "data"))
    ap.add_argument("--results", default=str(Path(__file__).resolve().parent.parent / "results"))
    ap.add_argument("--no-m6", action="store_true")
    ap.add_argument("--tau", type=float, default=TAU_MM)
    ap.add_argument("--module-name", default="FilePathCheckerModule")
    args = ap.parse_args()

    from render import Hangul
    from render_gt import find_sources
    from zonemap import zonemap
    from m6 import run_m6

    data = Path(args.data).resolve()
    split = json.loads((data / "split.json").read_text(encoding="utf-8"))
    docs = args.only or (list(split["docs"]) if args.split == "all" else split[args.split])
    found, missing, _ = find_sources(data, docs)
    if missing:
        sys.exit("정답 HWPX를 찾을 수 없음: " + ", ".join(d for d, _ in missing))
    self_check = args.pred == "GT"
    pred_dir = Path(args.pred).resolve() if not self_check else None
    out = Path(args.results).resolve() / args.exp
    (out / "docs").mkdir(parents=True, exist_ok=True)

    hwp = Hangul(args.module_name)
    rows, t_all = [], time.time()
    try:
        try:
            hver = ".".join(p.strip() for p in str(hwp.hwp.Version).split(","))
        except Exception:
            hver = "?"
        for i, d in enumerate(docs, 1):
            t0 = time.time()
            pages = split["docs"][d]["pages"]
            gt_dir = data / "gt" / d / "zones"
            if not (gt_dir / "zones.json").is_file():           # 정답 구역은 처음 한 번만
                print(f"[{i}/{len(docs)}] {d}: 정답 구역 만드는 중")
                zonemap(hwp, found[d], gt_dir, pages)
            gt_zones = load_zones(gt_dir / "zones.json")
            na = applicable(gt_zones)

            work = out / "work" / d
            pred = found[d] if self_check else pred_dir / f"{d}.hwpx"
            res, err = None, None
            stale = work / "zones" / "zones.json"
            if stale.is_file():                                  # 이전 실행 결과가 남아 M0를 속이지 않게
                stale.unlink()
            if pred.is_file():
                try:
                    zonemap(hwp, pred, work / "zones", pages if self_check else None)
                except Exception as ex:                          # 한글에서 안 열림·PDF 실패 → M0 = 0
                    err = f"렌더링 실패: {ex}"
                    try:
                        hwp.hwp.Clear(1)
                    except Exception:
                        pass
                res = evaluate(found[d], gt_dir, pred, work / "zones", args.tau)
                if res["M0"]["score"] == 1:
                    try:
                        draw(gt_zones, load_zones(work / "zones" / "zones.json"), res["detail"]["match"], work / "zones") 
                    except Exception as ex:
                        print(f" 매칭 그림 그리기 실패: {ex}")
            else:   
                err = "예측 파일 없음"
                res = evaluate(found[d], gt_dir, pred, work / "none", args.tau)

            s = {"M0": res["M0"]["score"]}
            for m in METRICS[1:]:
                if m == "M6":
                    continue
                s[m] = None if m in na else (res[m]["score"] if res.get(m) else None)
            # M6
            if "M6" in na or args.no_m6:
                s["M6"] = None
            elif s["M0"] == 0:
                s["M6"] = 0.0
            else:
                try:
                    m6 = run_m6(hwp, found[d], gt_dir, pred, work / "zones", work / "m6",
                                gt_edit_dir=data / "gt" / d / "m6_edit", pred_is_gt=self_check)
                    s["M6"] = m6["score"]
                    res["M6"] = m6
                except Exception as ex:
                    s["M6"] = None
                    res["M6"] = {"error": str(ex), "trace": traceback.format_exc()}
                    print(f"    M6 실패: {ex}")
            if s["M0"] == 0:                                     # 최종 점수 = M0 × Mk
                s = {m: (None if v is None else 0.0) for m, v in s.items()} | {"M0": 0}
            s["Overall"], comps = overall(s)
            extra = {"cer": (res.get("M1") or {}).get("cer"), "m2_error": (res.get("M2") or {}).get("error_rate"),
                     "m4a_emph": ((res.get("M4a") or {}).get("emphasis") or {}).get("score")}
            row = {"doc": d, "split": "dev" if d in split["dev"] else "test", "type": d.rsplit("_", 1)[0],
                   **s, **extra, "error": err or res["M0"].get("reason", "")}
            rows.append(row)
            (out / "docs" / f"{d}.json").write_text(
                json.dumps({"scores": s, "components": comps, "not_applicable": sorted(na), "error": err,
                            "result": res}, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            fmt = lambda v: "-" if v is None else f"{v:.3f}"
            print(f"[{i}/{len(docs)}] {d}: " + " ".join(f"{m} {fmt(s[m])}" for m in METRICS)
                  + f" | Overall {fmt(s['Overall'])} ({time.time() - t0:.0f}초)" + (f"  ({err})" if err else ""))
    finally:
        hwp.quit()

    cols = ["doc", "split", "type", *METRICS, "Overall", "cer", "m2_error", "m4a_emph", "error"]
    with open(out / "scores.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in cols})

    def means(rs):
        return {m: _mean([r[m] for r in rs]) for m in [*METRICS, "Overall"]}
    summary = {"docs": len(rows), "M0_pass_rate": _mean([r["M0"] for r in rows]), "mean": means(rows),
               "by_type": {t: means([r for r in rows if r["type"] == t]) for t in sorted({r["type"] for r in rows})}}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    meta = {"exp": args.exp, "evaluated_at": datetime.now().isoformat(timespec="seconds"),
            "pred_dir": "GT (자기 확인)" if self_check else str(pred_dir), "split": args.split, "docs": docs, "hangul_version": hver, "dpi": 300,
            "tau_mm": args.tau, "m6": not args.no_m6, "seconds": round(time.time() - t_all)}
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n문서 {len(rows)}개, M0 통과율 {summary['M0_pass_rate']:.2f}, "
          f"Overall 평균 {summary['mean']['Overall'] if summary['mean']['Overall'] is None else round(summary['mean']['Overall'], 4)}")
    print(f"→ {out / 'scores.csv'}")


if __name__ == "__main__":
    main()
