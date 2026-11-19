"""평가 요소마다 서로 다른 색을 칠한 HWPX 만들기 (정답 구역 추출용)

사용법:
    python colorize.py test_metrics.hwpx test_metrics_color.hwpx
    → test_metrics_color.hwpx            색 칠한 문서 (한글로 렌더링)
    → test_metrics_color.colors.json     색 → 요소 대응표

요소별 색 넣는 위치:
    문단        문단의 글자 모양을 복제해 음영색(shadeColor)만 바꿈 (글자색·밑줄·취소선은 원래대로)
                → 글자 칸이 면으로 칠해지고, 구역은 이 면으로만 정해짐
    수식        <hp:equation textColor>
    글상자·사각형·타원   테두리 <hp:lineShape color> + 안쪽 채우기 <hc:winBrush faceColor>
    선          <hp:lineShape color>
    표 칸       칸의 borderFill을 복제해 배경 채우기 색 (표 구역 = 칸 구역들을 감싸는 상자, zonemap.py)
    그림        같은 자리에 한 가지 색 PNG를 넣음 (content.hpf에 새 그림 등록)

색만 바꾸므로 줄 배치(lineseg)는 그대로 둔다.
필요 패키지: pip install lxml
"""
import argparse
import colorsys
import copy
import json
import re
import sys
import zipfile
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hwpx_parse import NS, local, parse_roots, section_names  # noqa: E402

HP = "{%s}" % NS["hp"]
HH = "{%s}" % NS["hh"]


def palette(n: int, avoid=()):
    """서로 다른 연한 색 n개 (흰색·회색 계열 제외).
    구역은 PDF에 적힌 색 값을 정확히 비교해 찾으므로(zones.py), 색이 서로 '정확히' 다르기만 하면 된다.
    연한 색을 쓰는 이유: 문단은 음영만 칠하고 글자는 원래 색(대개 검정)으로 두므로,
    확인용 그림에서 글자를 읽을 수 있게 (2026-11-17)
    avoid: 원래 문서에 쓰인 색 (표 테두리·칸 배경 등 칠하지 않는 부분과 겹치지 않게)"""
    used = {c.upper() for c in avoid} | {"#000000", "#FFFFFF"}
    cols = []
    for i in range(min(n, 600)):                # 앞쪽 600개: 황금비 간격으로 색상환을 돌아 눈으로 보기 좋게
        h = (i * 0.61803398875) % 1.0
        s = 0.45 if i % 2 == 0 else 0.3
        v = 1.0 if (i // 2) % 2 == 0 else 0.9
        r, g, b = colorsys.hsv_to_rgb(h, s, v)
        c = "#%02X%02X%02X" % (round(r * 255), round(g * 255), round(b * 255))
        if c not in used:
            used.add(c)
            cols.append(c)
    if len(cols) < n:                           # 나머지: 연하면서 회색이 아닌 색을 차례로 (서로 정확히 다르면 됨)
        for r in range(150, 256, 2):
            for g in range(150, 256, 2):
                for b in range(150, 256, 2):
                    if max(r, g, b) - min(r, g, b) < 40 or min(r, g, b) > 235:
                        continue                # 회색 계열·거의 흰색 제외
                    c = "#%02X%02X%02X" % (r, g, b)
                    if c not in used:
                        used.add(c)
                        cols.append(c)
                        if len(cols) == n:
                            return cols
    return cols[:n]


def xml_decl(raw: bytes) -> bytes:
    m = re.match(rb"\s*<\?xml[^>]*\?>", raw)
    return m.group(0) if m else b'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'


def dump(root, decl: bytes) -> bytes:
    return decl + etree.tostring(root, encoding="UTF-8", xml_declaration=False)


class CharShapes:
    """header.xml의 charPr를 색만 바꿔 복제한다. (원래 id, 색) → 새 id"""

    def __init__(self, header_root):
        self.box = header_root.find(f".//{HH}charProperties")
        self.by_id = {cp.get("id"): cp for cp in self.box.findall(HH + "charPr")}
        self.next_id = max(int(i) for i in self.by_id) + 1
        self.cache = {}

    def shaded(self, old_id: str, shade: str) -> str:
        """음영색(shadeColor)만 shade로 바꾼 복제본. 글자색·밑줄·취소선 색은 원래대로 둔다 (2026-11-17)
        - 구역 = 음영(글자 칸 면)만으로 정해짐 → 밑줄 유무 같은 스타일 차이가 위치(M5)에 섞이지 않음
        - 글자가 원래 색으로 보여 확인용 그림에서 어떤 내용끼리 짝지어졌는지 읽을 수 있음"""
        key = (old_id, shade)
        if key not in self.cache:
            cp = copy.deepcopy(self.by_id[old_id])
            cp.set("id", str(self.next_id))
            cp.set("shadeColor", shade)
            self.box.append(cp)
            self.cache[key] = str(self.next_id)
            self.next_id += 1
            self.box.set("itemCnt", str(len(self.box.findall(HH + "charPr"))))
        return self.cache[key]


SUPPORTED = ("paragraph", "equation", "textbox", "rect", "ellipse", "line", "cell", "picture")


class BorderFills:
    """표 칸 배경색: 칸이 가리키는 borderFill을 복제해 채우기 색만 바꾼다 (2026-11-19)"""

    def __init__(self, header_root):
        self.box = header_root.find(f".//{HH}borderFills")
        self.by_id = {bf.get("id"): bf for bf in self.box.findall(HH + "borderFill")}
        self.next_id = max(int(i) for i in self.by_id) + 1

    def filled(self, old_id: str, color: str) -> str:
        HC = "{%s}" % NS["hc"]
        bf = copy.deepcopy(self.by_id[old_id]) if old_id in self.by_id else etree.SubElement(
            etree.Element("x"), HH + "borderFill")
        bf.set("id", str(self.next_id))
        for old in bf.findall(HC + "fillBrush"):
            bf.remove(old)
        fb = etree.SubElement(bf, HC + "fillBrush")
        wb = etree.SubElement(fb, HC + "winBrush")
        wb.set("faceColor", color)
        wb.set("hatchColor", "#999999")
        wb.set("alpha", "0")
        self.box.append(bf)
        self.box.set("itemCnt", str(len(self.box.findall(HH + "borderFill"))))
        self.next_id += 1
        return bf.get("id")


def solid_png(color: str, size=8) -> bytes:
    """한 가지 색으로 채운 작은 PNG (그림을 이 색 그림으로 바꿔 구역을 찾음)"""
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (size, size), color).save(buf, "PNG")
    return buf.getvalue()
NEUTRAL_TEXT, NEUTRAL_FILL = "#000000", "#FFFFFF"      # 이번에 칠하지 않는 요소: 검정 글자, 흰 바탕


def colorize(src: Path, dst: Path, only=None):
    """only: 이번에 색칠할 eid 집합 (None = 전부). 나머지 요소는 검정 글자·흰 바탕·검정 선으로 바꿔
    원래 문서의 색(빨간 제목, 회색 상자 등)이 팔레트 색으로 잘못 잡히지 않게 한다."""
    with zipfile.ZipFile(src) as z:
        infos = z.infolist()
        files = {i.filename: z.read(i.filename) for i in infos}
        sec_names = section_names(z)

    header_raw = files["Contents/header.xml"]
    header = etree.fromstring(header_raw)
    sec_raw = [files[n] for n in sec_names]
    secs = [etree.fromstring(r) for r in sec_raw]

    pr = parse_roots(secs)
    els = pr.elements
    targets = [e for e in els if e.kind in SUPPORTED and (only is None or e.eid in only)]
    avoid = set(re.findall(r"#[0-9A-Fa-f]{6}", (header_raw + b"".join(sec_raw)).decode("utf-8", "ignore")))
    colors = dict(zip((e.eid for e in targets), palette(len(targets), avoid)))
    shapes = CharShapes(header)
    fills = BorderFills(header)
    new_bins = {}                                   # 새로 넣을 그림 파일 {경로: bytes}
    cmap, skipped = {}, []

    for e in els:
        node = pr.nodes[e.eid]
        color = colors.get(e.eid)
        if e.kind not in SUPPORTED:
            if (only is None or e.eid in only) and e.kind != "table":   # 표 구역은 칸 구역으로 만듦
                skipped.append((e.eid, e.kind, "아직 미지원"))
            continue
        text_c = color or NEUTRAL_TEXT
        if e.kind == "paragraph":
            if color:                              # 문단: 음영색만 칠함, 칠하지 않는 문단은 그대로
                for run in node:                   # 이 문단의 직속 run만 (안쪽 그릇 문단은 따로 칠함)
                    if local(run.tag) == "run" and run.get("charPrIDRef") is not None:
                        run.set("charPrIDRef", shapes.shaded(run.get("charPrIDRef"), color))
        elif e.kind == "equation":
            node.set("textColor", text_c)
        elif e.kind == "cell":                      # 표 칸: 배경색 (칸 안 문단 음영은 따로 칠해져 그 위에 그려짐)
            if color:
                node.set("borderFillIDRef", fills.filled(node.get("borderFillIDRef"), color))
        elif e.kind == "picture":                   # 그림: 같은 크기 자리에 한 가지 색 그림을 넣음
            if color:
                img = node.find(f"{{{NS['hc']}}}img")
                if img is None:
                    skipped.append((e.eid, e.kind, "hc:img 없음"))
                    continue
                item = f"clr_{e.eid}"
                img.set("binaryItemIDRef", item)
                new_bins[f"BinData/{item}.png"] = (item, solid_png(color))
        else:                                       # 글상자·사각형·타원·선
            ls = node.find(HP + "lineShape")
            if ls is None:
                if color:
                    skipped.append((e.eid, e.kind, "lineShape 없음"))
                continue
            ls.set("color", text_c)
            if e.kind != "line":                    # 면이 있는 개체는 안쪽도 채움
                brush = node.find(f".//{{{NS['hc']}}}winBrush")
                if brush is not None:
                    brush.set("faceColor", color or NEUTRAL_FILL)
                    brush.set("alpha", "0")
        if color:
            cmap[color] = {"eid": e.eid, "kind": e.kind, "parent": e.parent,
                           "text": e.text[:40] if e.text else (e.script or "")}

    # 다시 묶기 (mimetype 맨 앞·무압축, 나머지는 원래 순서와 압축 방식 유지)
    out = dict(files)
    out["Contents/header.xml"] = dump(header, xml_decl(header_raw))
    for n, r, root in zip(sec_names, sec_raw, secs):
        out[n] = dump(root, xml_decl(r))
    if new_bins:                                    # 새 그림을 목록(content.hpf)에 등록
        hpf = out["Contents/content.hpf"].decode("utf-8")
        items = "".join(f'<opf:item id="{iid}" href="{path}" media-type="image/png" isEmbeded="1"/>'
                        for path, (iid, _) in new_bins.items())
        hpf = hpf.replace("</opf:manifest>", items + "</opf:manifest>", 1)
        out["Contents/content.hpf"] = hpf.encode("utf-8")
    dst.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dst, "w") as z:
        z.writestr("mimetype", out["mimetype"], compress_type=zipfile.ZIP_STORED)
        for i in infos:
            if i.filename != "mimetype":
                z.writestr(i.filename, out[i.filename], compress_type=i.compress_type)
        for path, (_, data) in new_bins.items():
            z.writestr(path, data, compress_type=zipfile.ZIP_STORED)

    map_path = dst.with_suffix(".colors.json")
    map_path.write_text(json.dumps(cmap, ensure_ascii=False, indent=2), encoding="utf-8")
    return cmap, skipped, map_path


def main():
    ap = argparse.ArgumentParser(description="요소별 색 칠한 HWPX 만들기")
    ap.add_argument("src")
    ap.add_argument("dst")
    args = ap.parse_args()
    cmap, skipped, map_path = colorize(Path(args.src), Path(args.dst))
    print(f"색 칠한 요소 {len(cmap)}개 → {args.dst}")
    for c, v in cmap.items():
        print(f"  {c}  {v['eid']:4} {v['kind']:10} {v['text']!r}")
    for eid, kind, why in skipped:
        print(f"  건너뜀: {eid} {kind} ({why})")
    print(f"대응표 → {map_path}")


if __name__ == "__main__":
    main()
