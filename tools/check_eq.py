"""수식 VisualString 확인 실험 두 가지 (2026-11-09, 결과는 docs/hwpx xml rule.md 3.9)

실험 1 (고정성): VisualString을 다시 String으로 넣어 수식을 만들면 같은 VisualString이 나오는가
    python check_eq.py fixed check_math_normalization.hwpx

실험 2 (순서): HeadCtrl로 따라간 수식 순서가 XML(<hp:script>) 순서와 같은가,
              표·글상자 안 수식도 포함되는가
    python check_eq.py order eq_order_test.hwpx

--module-name : 레지스트리에 등록한 보안 모듈 값 이름 (기본 FilePathCheckerModule)
"""
import argparse
import html
import re
import zipfile

import win32com.client as win32


def connect(module_name):
    hwp = win32.Dispatch("HwpFrame.HwpObject")
    hwp.RegisterModule("FilePathCheckDLL", module_name)
    hwp.XHwpWindows.Item(0).Visible = True
    return hwp


def read_equations(hwp):
    """HeadCtrl부터 따라가며 수식(eqed)의 (String, VisualString) 목록"""
    out = []
    ctrl = hwp.HeadCtrl
    while ctrl:
        if ctrl.CtrlID == "eqed":
            p = ctrl.Properties
            out.append((p.Item("String"), p.Item("VisualString")))
        ctrl = ctrl.Next
    return out


def xml_scripts(path):
    """HWPX 안 section*.xml에서 <hp:script>를 문서 순서대로"""
    out = []
    with zipfile.ZipFile(path) as z:
        names = sorted(n for n in z.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n))
        for n in names:
            xml = z.read(n).decode("utf-8")
            for m in re.finditer(r"<hp:script[^>]*>(.*?)</hp:script>|<hp:script[^>]*/>", xml, re.S):
                out.append(html.unescape(m.group(1) or ""))
    return out


# ------------------------------------------------------------------ 실험 1

def test_fixed(hwp, src):
    hwp.Open(src, "", "forceopen:true;versionwarning:false")
    first = read_equations(hwp)
    hwp.Clear(1)                       # 빈 문서로

    # VisualString을 String으로 넣어 수식을 새로 만든다 (한 문단에 하나씩)
    for _, vis in first:
        pset = hwp.HParameterSet.HEqEdit
        hwp.HAction.GetDefault("EquationCreate", pset.HSet)
        pset.HSet.SetItem("String", vis)
        hwp.HAction.Execute("EquationCreate", pset.HSet)
        hwp.HAction.Run("BreakPara")   # 다음 문단으로
    second = read_equations(hwp)
    hwp.Clear(1)

    if len(second) != len(first):
        print(f"주의: 원본 {len(first)}개, 새로 만든 수식 {len(second)}개 (개수가 다름)")
    same = 0
    for i, ((_, v1), (s2, v2)) in enumerate(zip(first, second), 1):
        ok = v1 == v2
        same += ok
        mark = "같음" if ok else "다름"
        print(f"{i:2d} [{mark}] V1={v1!r}")
        if not ok:
            print(f"           V2={v2!r}")
    print(f"\n실험 1 결과: {same}/{min(len(first), len(second))}개 같음")


# ------------------------------------------------------------------ 실험 2

def test_order(hwp, src):
    hwp.Open(src, "", "forceopen:true;versionwarning:false")
    ctrl_list = [s for s, _ in read_equations(hwp)]
    hwp.Clear(1)
    xml_list = xml_scripts(src)

    print(f"HeadCtrl 수식 {len(ctrl_list)}개 / XML <hp:script> {len(xml_list)}개\n")
    n = max(len(ctrl_list), len(xml_list))
    same = 0
    for i in range(n):
        a = ctrl_list[i] if i < len(ctrl_list) else "(없음)"
        b = xml_list[i] if i < len(xml_list) else "(없음)"
        ok = a.strip() == b.strip()
        same += ok
        print(f"{i + 1:2d} [{'같음' if ok else '다름'}] HeadCtrl={a!r:30}  XML={b!r}")
    print(f"\n실험 2 결과: {same}/{n}개 순서 일치")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["fixed", "order"])
    ap.add_argument("src", help="HWPX 파일 경로")
    ap.add_argument("--module-name", default="FilePathCheckerModule")
    args = ap.parse_args()

    import os
    src = os.path.abspath(args.src)
    hwp = connect(args.module_name)
    try:
        test_fixed(hwp, src) if args.mode == "fixed" else test_order(hwp, src)
    finally:
        hwp.Clear(1)
        hwp.Quit()


if __name__ == "__main__":
    main()