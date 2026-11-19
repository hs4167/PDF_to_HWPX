"""정답 HWPX 일괄 렌더링

split.json에 있는 문서마다:
  1) 한글(다른 이름으로 저장 → PDF)로 문서 전체를 PDF로 저장       → data/gt/{doc}/full.pdf
  2) 평가 쪽만 잘라 입력 PDF 생성                     → data/inputs/{doc}.pdf
  3) 평가 쪽을 300 DPI PNG로 저장 (PyMuPDF)           → data/gt/{doc}/render/page_1.png ...
  4) 기록                                              → data/gt/{doc}/meta.json, data/render_log.csv

data 폴더 구조 (원본):
    data/
    ├── split.json
    ├── 시험지(exam)/exam_0.hwpx ...
    ├── 한글논문(paper)/paper_0.hwpx ...
    ├── 법률양식(legal)/ ...  이력서(resume)/ ...  보고서(report)/ ...

사용법 (Windows, 한글 + 보안 모듈 등록 필요, 프로젝트 폴더에서 실행):
    python render_gt.py                          # data/ 전체 처리, 결과도 data/ 안에
    python render_gt.py --only exam_0 --show     # 문서 하나만 시험
    python render_gt.py --skip-existing          # 이미 처리한 문서는 건너뛰기
    python render_gt.py --data D:\\data           # data 폴더 위치가 다를 때 (기본: scripts 바로 위의 data)

필요 패키지: pip install pywin32 pymupdf
"""
import argparse
import csv
import hashlib
import json
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

try:
    import pymupdf as fitz  # PyMuPDF (새 이름)
except ImportError:
    import fitz             # PyMuPDF (예전 이름)


# ---------------------------------------------------------------- 공통 유틸

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def category_dirs(data_root: Path) -> dict:
    """data 폴더의 '한글이름(유형)' 폴더를 찾아 {유형: 폴더} 로 돌려준다.
    예: '시험지(exam)' → {'exam': Path('.../시험지(exam)')}"""
    cats = {}
    for p in data_root.iterdir():
        if p.is_dir() and p.name.endswith(")") and "(" in p.name:
            key = p.name[p.name.rindex("(") + 1:-1].strip()
            cats[key] = p
    return cats


def find_sources(data_root: Path, doc_ids):
    """{유형}_{번호}.hwpx를 '…(유형)' 폴더에서 찾는다. 예: exam_0 → 시험지(exam)/exam_0.hwpx"""
    cats = category_dirs(data_root)
    found, missing = {}, []
    for d in doc_ids:
        cat = d.rsplit("_", 1)[0]
        path = cats.get(cat, data_root / "__없음__") / f"{d}.hwpx"
        if path.is_file():
            found[d] = path
        else:
            missing.append((d, path))
    return found, missing, cats


def wait_for_file(path: Path, timeout: float = 60.0) -> bool:
    """PDF가 다 써질 때까지 기다린다 (크기가 두 번 연속 같으면 완료로 봄)."""
    end = time.time() + timeout
    last = -1
    while time.time() < end:
        if path.exists():
            size = path.stat().st_size
            if size > 0 and size == last:
                return True
            last = size
        time.sleep(0.5)
    return path.exists() and path.stat().st_size > 0


# ---------------------------------------------------------------- PDF → 입력 PDF, PNG

def make_inputs_and_pngs(full_pdf: Path, pages, input_pdf: Path, render_dir: Path, dpi: int):
    """pages: 1부터 시작하는 쪽 번호 목록, None이면 전체. 반환: (전체 쪽 수, 사용한 쪽 목록)"""
    src = fitz.open(full_pdf)
    total = src.page_count
    use = list(range(1, total + 1)) if pages is None else list(pages)
    bad = [p for p in use if p < 1 or p > total]
    if bad:
        raise ValueError(f"평가 쪽 {bad}가 문서 범위(1~{total})를 벗어남")

    # 입력 PDF: 평가 쪽만 잘라냄 (이미 그려진 쪽을 그대로 옮기므로 모양이 원본과 같음)
    out = fitz.open()
    for p in use:
        out.insert_pdf(src, from_page=p - 1, to_page=p - 1)
    input_pdf.parent.mkdir(parents=True, exist_ok=True)
    out.save(input_pdf)
    out.close()

    # 정답 PNG: 평가 쪽을 순서대로 page_1, page_2 ...
    if render_dir.exists():
        shutil.rmtree(render_dir)
    render_dir.mkdir(parents=True)
    for k, p in enumerate(use, 1):
        src[p - 1].get_pixmap(dpi=dpi).save(render_dir / f"page_{k}.png")
    src.close()
    return total, use


# ---------------------------------------------------------------- 한글

class Hangul:
    def __init__(self, module_name: str, show: bool):
        import win32com.client as win32  # Windows에서만 필요하므로 여기서 불러옴
        self.hwp = win32.Dispatch("HwpFrame.HwpObject")
        ok = self.hwp.RegisterModule("FilePathCheckDLL", module_name)
        if not ok:
            print(f"경고: 보안 모듈 등록 실패 ({module_name}). 보안 창이 뜰 수 있습니다.")
        self.hwp.XHwpWindows.Item(0).Visible = show

    def version(self) -> str:
        """한글 버전. 한글 2024는 '13, 0, 0, 645' 같은 문자열을 돌려준다 → '13.0.0.645'"""
        v = self.hwp.Version
        if isinstance(v, str):
            return ".".join(part.strip() for part in v.split(","))
        v = int(v)  # 설명서상 숫자(바이트 단위)로 돌려주는 경우
        return f"{(v >> 24) & 255}.{(v >> 16) & 255}.{(v >> 8) & 255}.{v & 255}"

    def to_pdf(self, src: Path, dst: Path) -> int:
        """HWPX를 열어 문서 전체를 PDF로 저장. 반환: 한글 기준 쪽 수"""
        hwp = self.hwp
        if not hwp.Open(str(src), "", "forceopen:true;versionwarning:false"):
            raise RuntimeError("한글에서 파일 열기 실패")
        try:
            page_count = int(hwp.PageCount)
            if dst.exists():
                dst.unlink()
            dst.parent.mkdir(parents=True, exist_ok=True)
            # 다른 이름으로 저장 → PDF (2026-11-19, 인쇄 방식 PrintToPDF에서 변경. 결과가 같음을 확인)
            if not hwp.SaveAs(str(dst), "PDF", ""):
                raise RuntimeError("PDF 저장(SaveAs) 실패")
        finally:
            hwp.Clear(1)  # 저장하지 않고 닫기
        if not wait_for_file(dst):
            raise RuntimeError("PDF 파일이 만들어지지 않음")
        return page_count

    def quit(self):
        try:
            self.hwp.Quit()
        except Exception:
            pass


# ---------------------------------------------------------------- 메인

def main() -> None:
    ap = argparse.ArgumentParser(description="정답 HWPX 일괄 렌더링 (PDF + 300 DPI PNG)")
    # 기본값: 이 파일(scripts/) 바로 위 폴더의 data/ → 어느 폴더에서 실행해도 같음
    ap.add_argument("--data", default=str(Path(__file__).resolve().parent.parent / "data"),
                    help="data 폴더 (안에 split.json과 '시험지(exam)' 같은 유형 폴더가 있음)")
    ap.add_argument("--out", default=None, help="결과를 쓸 폴더 (기본: --data와 같은 폴더)")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--only", nargs="*", help="이 문서들만 처리 (예: exam_0 paper_3)")
    ap.add_argument("--skip-existing", action="store_true", help="meta.json이 있는 문서는 건너뛰기")
    ap.add_argument("--module-name", default="FilePathCheckerModule",
                    help="레지스트리에 등록한 보안 모듈 값 이름")
    ap.add_argument("--show", action="store_true", help="한글 창 보이기")
    args = ap.parse_args()

    data_root = Path(args.data).resolve()
    out_root = Path(args.out).resolve() if args.out else data_root
    split_path = data_root / "split.json"
    if not split_path.is_file():
        sys.exit(f"오류: {split_path}가 없습니다. --data로 data 폴더 위치를 넣어 주세요.")
    print(f"data 폴더: {data_root}")
    split = json.loads(split_path.read_text(encoding="utf-8"))
    docs = split["docs"]
    dev = set(split.get("dev", []))
    doc_ids = args.only if args.only else list(docs)
    unknown = [d for d in doc_ids if d not in docs]
    if unknown:
        sys.exit(f"오류: split.json에 없는 문서: {unknown}")

    found, missing, cats = find_sources(data_root, doc_ids)
    print("유형 폴더:", ", ".join(f"{k} → {v.name}" for k, v in sorted(cats.items())))
    if missing:
        for d, path in missing:
            print(f"오류: {d}.hwpx를 찾을 수 없음 (찾은 위치: {path})")
        sys.exit("원본 파일을 정리한 뒤 다시 실행하세요.")

    hangul = Hangul(args.module_name, args.show)
    log_rows = []
    try:
        hver = hangul.version()
        print(f"한글 버전: {hver}, DPI: {args.dpi}, 문서 {len(doc_ids)}개\n")

        for i, d in enumerate(doc_ids, 1):
            gt_dir = out_root / "gt" / d
            meta_path = gt_dir / "meta.json"
            if args.skip_existing and meta_path.exists():
                print(f"[{i}/{len(doc_ids)}] {d}: 건너뜀 (이미 있음)")
                continue

            src = found[d]
            t0 = time.time()
            row = {"doc_id": d, "status": "ok", "error": ""}
            try:
                gt_dir.mkdir(parents=True, exist_ok=True)
                full_pdf = gt_dir / "full.pdf"

                hwp_pages = hangul.to_pdf(src, full_pdf)
                total, used = make_inputs_and_pngs(
                    full_pdf, docs[d]["pages"], out_root / "inputs" / f"{d}.pdf",
                    gt_dir / "render", args.dpi)

                meta = {
                    "doc_id": d,
                    "split": "dev" if d in dev else "test",
                    "source_name": docs[d].get("source", ""),
                    "source_file": src.name,
                    "source_path": str(src.relative_to(data_root)),
                    "source_sha256": sha256(src),
                    "page_count_hangul": hwp_pages,
                    "page_count_pdf": total,
                    "eval_pages": used,
                    "hangul_version": hver,
                    "dpi": args.dpi,
                    "renderer": "Hangul SaveAs PDF -> PyMuPDF",
                    "rendered_at": datetime.now().isoformat(timespec="seconds"),
                }
                meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

                warn = "" if hwp_pages == total else f" (경고: 한글 {hwp_pages}쪽 / PDF {total}쪽)"
                print(f"[{i}/{len(doc_ids)}] {d}: 전체 {total}쪽, 평가 쪽 {used}, "
                      f"{time.time() - t0:.1f}초{warn}")
                row.update(page_count=total, eval_pages=" ".join(map(str, used)))
            except Exception as e:
                row.update(status="error", error=str(e))
                print(f"[{i}/{len(doc_ids)}] {d}: 실패 - {e}")
            log_rows.append(row)
    finally:
        hangul.quit()

    # 실행 기록 (이번 실행분)
    log_path = out_root / "render_log.csv"
    with open(log_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["doc_id", "status", "page_count", "eval_pages", "error"])
        w.writeheader()
        w.writerows(log_rows)
    fails = [r["doc_id"] for r in log_rows if r["status"] != "ok"]
    print(f"\n완료: 성공 {len(log_rows) - len(fails)}개, 실패 {len(fails)}개 → {log_path}")
    if fails:
        print("실패 문서:", " ".join(fails))
        print("다시 실행: --only " + " ".join(fails))


if __name__ == "__main__":
    main()