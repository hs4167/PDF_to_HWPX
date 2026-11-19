"""HWPX → PDF → 300 DPI PNG (한글 다른 이름으로 저장 → PDF + PyMuPDF). Windows + 한글 필요

사용법:
    python render.py test_metrics_color.hwpx out/color
    → out/color/full.pdf, out/color/page_1.png, page_2.png ..., out/color/equations.json

    여러 파일을 한 번에 (한글을 한 번만 실행):
    python render.py a.hwpx out/a b.hwpx out/b

    평가 쪽만 PNG로 (정답 색칠본: 5, 6쪽 → page_1, page_2):
    python render.py exam_1_color.hwpx out/gt_color --pages 16 17

필요 패키지: pip install pywin32 pymupdf
"""
import argparse
import sys
import time
from pathlib import Path

try:
    import pymupdf as fitz
except ImportError:
    import fitz


class Hangul:
    def __init__(self, module_name="FilePathCheckerModule", show=False, timeout=60, retries=2):
        """timeout: PDF가 써지기를 기다리는 시간(초). retries: 멈추면 한글을 다시 켜고 재시도하는 횟수
        PDF는 "다른 이름으로 저장 → PDF"(SaveAs)로 만든다 (2026-11-19, 인쇄 방식 PrintToPDF에서 변경.
        같은 색칠본으로 구역·글자 위치가 같음을 확인, 인쇄 진행 창이 뜨지 않음)"""
        self.timeout, self.retries = timeout, retries
        self.module_name, self.show = module_name, show
        self._start()

    def _start(self):
        import win32com.client as win32
        self.hwp = win32.Dispatch("HwpFrame.HwpObject")
        if not self.hwp.RegisterModule("FilePathCheckDLL", self.module_name):
            print(f"경고: 보안 모듈 등록 실패 ({self.module_name})")
        self.hwp.XHwpWindows.Item(0).Visible = self.show

    def restart(self):
        """멈춘 한글을 끄고 새로 켠다"""
        import subprocess
        self.quit()
        subprocess.run(["taskkill", "/f", "/im", "Hwp.exe"], capture_output=True)
        time.sleep(2)
        self._start()

    def open(self, src: Path) -> bool:
        return bool(self.hwp.Open(str(src), "", "forceopen:true;versionwarning:false"))

    def equations(self) -> list:
        """열린 문서의 수식을 HeadCtrl 순서(= XML 순서)로. [{string, visual}, ...]"""
        out = []
        ctrl = self.hwp.HeadCtrl
        while ctrl:
            if ctrl.CtrlID == "eqed":
                p = ctrl.Properties
                out.append({"string": p.Item("String"), "visual": p.Item("VisualString")})
            ctrl = ctrl.Next
        return out

    def to_pdf(self, src: Path, dst: Path, eqs: list = None) -> int:
        """eqs에 빈 리스트를 넘기면 같은 열기에서 수식 VisualString도 채워 준다.
        PDF 저장이 멈추면 한글을 다시 켜고 retries번까지 다시 시도한다"""
        for attempt in range(self.retries + 1):
            try:
                if eqs is not None:
                    eqs.clear()
                return self._to_pdf_once(src, dst, eqs)
            except TimeoutError as ex:
                if attempt == self.retries:
                    raise RuntimeError(str(ex))
                print(f"    {ex} → 한글을 다시 켜고 재시도 ({attempt + 1}/{self.retries})")
                self.restart()

    def _to_pdf_once(self, src: Path, dst: Path, eqs: list = None) -> int:
        hwp = self.hwp
        if not self.open(src):
            raise RuntimeError(f"한글에서 열기 실패: {src}")
        try:
            pages = int(hwp.PageCount)
            if eqs is not None:
                eqs.extend(self.equations())
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                dst.unlink()
            if not hwp.SaveAs(str(dst), "PDF", ""):     # 다른 이름으로 저장 → PDF
                raise RuntimeError("PDF 저장(SaveAs) 실패")
            # PDF가 다 써질 때까지 문서를 닫지 않고 기다린다 (크기가 0보다 크고 두 번 연속 같으면 완료)
            end = time.time() + self.timeout
            last = -1
            while time.time() < end:
                size = dst.stat().st_size if dst.exists() else -1
                if size > 0 and size == last:
                    break
                last = size
                time.sleep(0.5)
            else:
                raise TimeoutError(f"PDF가 {self.timeout}초 안에 써지지 않음 ({dst.name}, {max(last, 0)} bytes)")
        finally:
            try:
                hwp.Clear(1)
            except Exception:
                pass
        return pages

    def quit(self):
        try:
            self.hwp.Quit()
        except Exception:
            pass


def pdf_to_pngs(pdf: Path, out_dir: Path, dpi=300, pages=None):
    doc = fitz.open(pdf)
    use = [p for p in pages if p <= doc.page_count] if pages else list(range(1, doc.page_count + 1))
    out = []
    for k, p in enumerate(use, 1):
        path = out_dir / f"page_{k}.png"
        doc[p - 1].get_pixmap(dpi=dpi).save(path)
        out.append(path)
    doc.close()
    return out


def render(hwp: Hangul, src: Path, out_dir: Path, dpi=300, pages=None):
    """→ out_dir/full.pdf, page_k.png, equations.json"""
    from equations import save_equations
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf = out_dir / "full.pdf"
    eqs = []
    hwp.to_pdf(src, pdf, eqs)
    save_equations(eqs, out_dir / "equations.json", src.name)
    return pdf_to_pngs(pdf, out_dir, dpi, pages)


def main():
    ap = argparse.ArgumentParser(description="HWPX → PDF → PNG")
    ap.add_argument("pairs", nargs="+", help="HWPX 출력폴더 HWPX 출력폴더 ...")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--pages", type=int, nargs="*",
                    help="이 쪽만 PNG로 (1부터, 결과는 page_1, page_2 ... 순서로). 정답 색칠 렌더링에서 평가 쪽만 뽑을 때")
    ap.add_argument("--module-name", default="FilePathCheckerModule")
    ap.add_argument("--show", action="store_true")
    args = ap.parse_args()
    if len(args.pairs) % 2:
        sys.exit("HWPX 파일과 출력 폴더를 짝지어 넣으세요.")
    for src in args.pairs[::2]:                 # 한글을 켜기 전에 입력부터 확인
        p = Path(src)
        if p.suffix.lower() != ".hwpx":
            sys.exit(f"입력은 .hwpx 파일이어야 합니다: {src}")
        if not p.is_file():
            sys.exit(f"파일이 없습니다: {src}")

    hwp = Hangul(args.module_name, args.show)
    try:
        for src, out in zip(args.pairs[::2], args.pairs[1::2]):
            pngs = render(hwp, Path(src).resolve(), Path(out).resolve(), args.dpi, args.pages or None)
            print(f"{src} → {out} ({len(pngs)}쪽)")
    finally:
        hwp.quit()


if __name__ == "__main__":
    main()
