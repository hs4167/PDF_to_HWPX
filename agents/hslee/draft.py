"""입력 PDF → ir.json 초안 (LLM 없이 규칙으로). LLM은 이 초안을 edit로 다듬는다

    python draft.py --input data/inputs/paper_0.pdf --work 작업폴더     # ir.json, eq_sheet_k.png, draft_notes.md

PDF에서 읽은 값만으로 채우는 것
    쪽 크기·여백, 다단(2단)과 단 구분선, 문단(줄 묶기)과 문단 모양(정렬·들여쓰기·줄 간격·문단 위 간격),
    글자 모양(글꼴·크기·굵게·기울임·색·위 첨자·밑줄), 표(선으로 격자·병합·테두리·배경), 그림(crop:), 벡터 그림 영역(crop:),
    선·사각형 도형, 머리말·꼬리말·쪽 번호(여러 쪽에 반복되는 줄), 수식 자리(크기·기준선)
LLM에게 남기는 것
    수식 스크립트(TODO_EQ_n → eq_sheet_k.png를 보고), Type3 글꼴(원래 이름 모름)의 글꼴 고르기, 띄어쓰기 확인,
    문단 스타일 이름, 각주, 글상자처럼 규칙으로 못 찾는 구조
"""
import argparse
import json
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

import pymupdf as fitz

PT = 25.4 / 72                     # 1pt = mm
EQ_FONT = re.compile(r"hyhwpeq", re.I)
MARKER = re.compile(r"^\s*(\d{1,3}[.)]|\(\d{1,3}\)|[①-⑳]|[㉠-㉭]|[㉮-㉻]|[가-하][.)]|\([가-하]\)|[ⅰ-ⅹⅠ-Ⅹ]+[.)]|"
                    r"[○●□■◦▪•\-–―·※◎◇◆▶►▷▸☐✓]|[A-Za-z][.)]\s)")
PAGE_NUM = re.compile(r"^[-–―(\[]?\s*#\s*[-–―)\]]?$|^#\s*/\s*#$|^-\s*#\s*/\s*#\s*-$")

# PDF 글꼴 이름 → 한글 글꼴 이름 (pipeline.PDF_FONT_KO와 같은 표, 순환 import를 피하려고 따로 둠)
FONT_KO = {
    "hcrbatang": "함초롬바탕", "hcrdotum": "함초롬돋움", "h2hdrm": "HY헤드라인M", "h2gtrm": "HY견고딕",
    "h2mjrm": "HY견명조", "haansoftbatang": "한컴바탕", "haansoftdotum": "한컴돋움",
    "hansantteutdotum": "한컴 산뜻돋움", "malgungothic": "맑은 고딕", "batang": "바탕", "dotum": "돋움",
    "gulim": "굴림", "gungsuh": "궁서", "hywulm": "HY울릉도M", "timesnewromanps": "Times New Roman",
    "timesnewroman": "Times New Roman", "bookantiqua": "Book Antiqua", "calibri": "Calibri", "arial": "Arial",
    "symbol": "Symbol", "wingdings": "Wingdings",
}
DEFAULT_FONT = "함초롬바탕"


def r2(v):
    return round(float(v), 2)


def font_ko(name: str) -> tuple[str, bool]:
    """PDF 글꼴 이름 → (한글 글꼴 이름, 이름에 Bold가 있는지). Type3(T1, T4 …)는 모름 → 기본 글꼴"""
    base = name.split("+", 1)[-1]
    try:
        fixed = base.encode("latin1").decode("cp949")
        if fixed != base and any("가" <= ch <= "힣" for ch in fixed):
            base = fixed
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    bold = bool(re.search(r"bold|black|heavy", base, re.I))
    if re.fullmatch(r"T\d+", base):
        return DEFAULT_FONT, bold
    if any("가" <= ch <= "힣" for ch in base):
        return re.sub(r"[,-](Bold|Italic|Regular)$", "", base), bold
    key = re.sub(r"[,-]?(bold|italic|regular|mt|psmt|ps-boldmt|boldmt|oblique)+$", "", re.sub(r"[\s_]", "", base).lower())
    key = re.sub(r"(ps)?-?(bold)?(mt)?$", "", key)
    for k, v in FONT_KO.items():
        if key.startswith(k) or k.startswith(key) and len(key) >= 4:
            return v, bold
    return (base if len(base) < 40 else DEFAULT_FONT), bold


# ============================================================================ 1. PDF 읽기

def read_page(page, pno):
    """글자(rawdict) → 줄 목록. 수식 글자(HyhwpEQ)는 따로"""
    lines, eq_chars = [], []
    seen = defaultdict(list)                     # 겹쳐 찍은 글자(굵게 흉내) 찾기: (글자, 기준선) → 놓인 x
    raw = page.get_text("rawdict", flags=fitz.TEXT_PRESERVE_WHITESPACE)
    # 보이지 않는 글자(alpha 0)는 보이는 같은 글자가 근처에 있으면 버림 (글자를 그림으로 그리고 따로 넣은 글자 층)
    visible = defaultdict(list)
    for b in raw["blocks"]:
        for l in b.get("lines", []):
            for s in l["spans"]:
                if s.get("alpha", 255) != 0:
                    for ch in s["chars"]:
                        if ch["c"].strip():
                            visible[ch["c"]].append((ch["origin"][0] * PT, ch["origin"][1] * PT))
    for b in raw["blocks"]:
        if b["type"] != 0:
            continue
        for l in b["lines"]:
            if abs(l["dir"][1]) > 0.1 or l["dir"][0] < 0:       # 세로·뒤집힌 글자는 건너뜀
                continue
            chars = []
            for s in l["spans"]:
                fname, fbold = font_ko(s["font"])
                eq = bool(EQ_FONT.search(s["font"]))
                hidden = s.get("alpha", 255) == 0
                for ch in s["chars"]:
                    c = ch["c"]
                    if not c or c == "\x00":
                        continue
                    if hidden and any(abs(ox - ch["origin"][0] * PT) < 1.5 and abs(oy - ch["origin"][1] * PT) < 1.5
                                      for ox, oy in visible.get(c, ())):
                        continue
                    x0, y0, x1, y1 = (v * PT for v in ch["bbox"])
                    d = {"c": c, "x0": x0, "y0": y0, "x1": x1, "y1": y1, "oy": ch["origin"][1] * PT, "hidden": hidden,
                         "block": id(b),
                         "size": round(s["size"] * 2) / 2 if abs(s["size"] - round(s["size"] * 2) / 2) < 0.06 else round(s["size"], 1),
                         "font": fname, "pdf_font": s["font"].split("+", 1)[-1],
                         "bold": fbold or bool(s["flags"] & fitz.TEXT_FONT_BOLD),
                         "italic": bool(s["flags"] & fitz.TEXT_FONT_ITALIC),
                         "super": bool(s["flags"] & fitz.TEXT_FONT_SUPERSCRIPT),
                         "color": f"#{s['color']:06X}", "underline": False}
                    (eq_chars if eq else chars).append(d)
            chars = [c for c in chars if c["x1"] > c["x0"] - 0.01]
            kept = []
            for c in chars:
                if c["c"].strip():
                    key = (c["c"], round(c["oy"] * 2))
                    dup = next((k for k in seen[key] if abs(k["x0"] - c["x0"]) < 0.25 * c["size"] * PT), None)
                    if dup is not None:
                        dup["bold"] = True
                        continue
                    seen[key].append(c)
                kept.append(c)
            chars = kept
            if any(c["c"].strip() for c in chars):
                lines.append(make_line(chars, pno))
    return merge_hidden(lines, pno), eq_chars


def merge_hidden(lines, pno):
    """보이지 않는 글자만 있는 줄(글자를 그림으로 그리고 따로 넣은 글자 층)은 좌표가 낱말마다 흩어져 있음 →
    같은 블록의 줄을 첫 줄 자리에서 한 줄로 이어 붙임 (글자 간격은 크기만큼으로 가정)"""
    out, groups = [], {}
    for l in lines:
        if all(c.get("hidden") for c in l["chars"]):
            key = l["chars"][0]["block"]
            if key in groups:
                g = groups[key]
                x = g["chars"][-1]["x1"]
                for c in sorted(l["chars"], key=lambda c: c["x0"]):
                    w = c["x1"] - c["x0"]
                    dy = g["chars"][0]["oy"] - c["oy"]
                    c.update(x0=x, x1=x + w, y0=c["y0"] + dy, y1=c["y1"] + dy, oy=c["oy"] + dy)
                    x += w
                    g["chars"].append(c)
                continue
            groups[key] = l
        out.append(l)
    return [make_line(l["chars"], pno) if l in groups.values() else l for l in out]


def make_line(chars, pno):
    chars = sorted(chars, key=lambda c: c["x0"])
    vis = [c for c in chars if c["c"].strip()] or chars
    size = Counter(c["size"] for c in vis).most_common(1)[0][0]
    main = [c for c in vis if c["size"] == size]
    return {"page": pno, "chars": chars, "eqs": [], "size": size,
            "x0": min(c["x0"] for c in vis), "x1": max(c["x1"] for c in vis),
            "y0": min(c["y0"] for c in vis), "y1": max(c["y1"] for c in vis),
            "base": statistics.median(c["oy"] for c in main)}


def line_text(l):
    return "".join(c["c"] for c in l["chars"]).strip()


def cluster_eqs(eq_chars):
    """수식 글자를 덩어리(수식 하나)로 묶음: 가까운 글자끼리 (분수의 위·아래도)"""
    n = len(eq_chars)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    order = sorted(range(n), key=lambda i: eq_chars[i]["x0"])
    for ii, i in enumerate(order):
        a = eq_chars[i]
        sa = a["size"] * PT
        for j in order[ii + 1:]:
            b = eq_chars[j]
            if b["x0"] - a["x1"] > 0.45 * sa + 0.3:
                break
            sb = b["size"] * PT
            dy = max(0.0, max(a["y0"], b["y0"]) - min(a["y1"], b["y1"]))
            if dy < 0.45 * max(sa, sb):
                parent[find(i)] = find(j)
    groups = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(eq_chars[i])
    out = []
    for g in groups.values():
        vis = [c for c in g if c["c"].strip()] or g
        size = Counter(c["size"] for c in vis).most_common(1)[0][0]
        x0, y0 = min(c["x0"] for c in vis), min(c["y0"] for c in vis)
        x1, y1 = max(c["x1"] for c in vis), max(c["y1"] for c in vis)
        base = statistics.median(c["oy"] for c in vis if c["size"] == size)
        out.append({"x0": x0, "y0": y0, "x1": x1, "y1": y1, "size": size, "base": base, "n": len(vis)})
    return out


# ============================================================================ 2. 선·면 → 표, 그림 영역, 도형

def read_drawings(page):
    segs, fills, others = [], [], []
    for d in page.get_drawings():
        stroke = d.get("color")
        fill = d.get("fill")
        w = (d.get("width") or 0) * PT
        col = "#" + "".join(f"{round(v * 255):02X}" for v in stroke[:3]) if stroke else None
        fcol = "#" + "".join(f"{round(v * 255):02X}" for v in fill[:3]) if fill else None
        dashed = d.get("dashes") not in (None, "[] 0", "[] 0.0")
        simple = True
        for it in d["items"]:
            if it[0] == "l" and stroke:
                p, q = it[1], it[2]
                add_seg(segs, p.x * PT, p.y * PT, q.x * PT, q.y * PT, w, col, dashed)
            elif it[0] in ("re", "qu"):
                r = it[1].rect if it[0] == "qu" else it[1]
                x0, y0, x1, y1 = r.x0 * PT, r.y0 * PT, r.x1 * PT, r.y1 * PT
                if x1 - x0 < 0.8 and y1 - y0 > 1:              # 가는 사각형 = 세로선
                    add_seg(segs, (x0 + x1) / 2, y0, (x0 + x1) / 2, y1, max(x1 - x0, w), fcol or col, False)
                elif y1 - y0 < 0.8 and x1 - x0 > 1:            # 가는 사각형 = 가로선
                    add_seg(segs, x0, (y0 + y1) / 2, x1, (y0 + y1) / 2, max(y1 - y0, w), fcol or col, False)
                else:
                    if fcol and fill and d.get("type") in ("f", "fs"):
                        fills.append({"x0": x0, "y0": y0, "x1": x1, "y1": y1, "color": fcol})
                    if stroke and d.get("type") in ("s", "fs"):
                        for a, b, c_, e in ((x0, y0, x1, y0), (x0, y1, x1, y1), (x0, y0, x0, y1), (x1, y0, x1, y1)):
                            add_seg(segs, a, b, c_, e, w, col, dashed, rect=True)
            else:
                simple = False
        if not simple or any(it[0] == "l" for it in d["items"]) and not stroke:
            r = d["rect"]
            others.append({"x0": r.x0 * PT, "y0": r.y0 * PT, "x1": r.x1 * PT, "y1": r.y1 * PT,
                           "n": len(d["items"]), "curve": any(it[0] == "c" for it in d["items"])})
        elif any(it[0] == "l" for it in d["items"]) and len(d["items"]) > 1:
            # 직선 여러 개로 된 경로 (꺾은선·화살표 등)는 다른 개체로도 기록 (격자가 아니면 그림 영역 후보)
            r = d["rect"]
            ls = [it for it in d["items"] if it[0] == "l"]
            if any(abs(it[1].x - it[2].x) > 0.5 and abs(it[1].y - it[2].y) > 0.5 for it in ls):
                others.append({"x0": r.x0 * PT, "y0": r.y0 * PT, "x1": r.x1 * PT, "y1": r.y1 * PT,
                               "n": len(d["items"]), "curve": False})
    return segs, fills, others


def add_seg(segs, x0, y0, x1, y1, w, col, dashed, rect=False):
    if abs(y1 - y0) < 0.35 and abs(x1 - x0) > 0.3:
        segs.append({"o": "h", "a": min(x0, x1), "b": max(x0, x1), "p": (y0 + y1) / 2, "w": w, "color": col or "#000000",
                     "dash": dashed, "rect": rect})
    elif abs(x1 - x0) < 0.35 and abs(y1 - y0) > 0.3:
        segs.append({"o": "v", "a": min(y0, y1), "b": max(y0, y1), "p": (x0 + x1) / 2, "w": w, "color": col or "#000000",
                     "dash": dashed, "rect": rect})


def seg_box(s):
    return (s["a"], s["p"], s["b"], s["p"]) if s["o"] == "h" else (s["p"], s["a"], s["p"], s["b"])


def touch(b1, b2, tol=0.6):
    return not (b1[2] + tol < b2[0] or b2[2] + tol < b1[0] or b1[3] + tol < b2[1] or b2[3] + tol < b1[1])


def components(boxes, tol):
    n = len(boxes)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(n):
        for j in range(i + 1, n):
            if touch(boxes[i], boxes[j], tol):
                parent[find(i)] = find(j)
    g = defaultdict(list)
    for i in range(n):
        g[find(i)].append(i)
    return list(g.values())


def cluster_vals(vals, tol=0.8):
    out = []
    for v in sorted(vals):
        if out and v - out[-1][-1] <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(c) / len(c) for c in out]


def covered(segs, o, p, a, b, tol=0.8):
    """o 방향 선들이 위치 p에서 구간 [a, b]를 얼마나 덮는지 (0~1)과 덮는 선 하나"""
    ivs, best = [], None
    for s in segs:
        if s["o"] == o and abs(s["p"] - p) <= tol and s["b"] > a and s["a"] < b:
            ivs.append((max(a, s["a"]), min(b, s["b"])))
            best = best or s
    if not ivs or b <= a:
        return 0.0, None
    ivs.sort()
    tot, cur = 0.0, list(ivs[0])
    for x, y in ivs[1:]:
        if x <= cur[1]:
            cur[1] = max(cur[1], y)
        else:
            tot += cur[1] - cur[0]
            cur = [x, y]
    tot += cur[1] - cur[0]
    return tot / (b - a), best


def detect_tables(segs, fills, page_w, page_h):
    """선 묶음 → 표 (격자, 병합, 칸 테두리·배경). 남은 선은 도형 후보"""
    groups = components([seg_box(s) for s in segs], 0.6)
    tables, used = [], set()
    for g in groups:
        ss = [segs[i] for i in g]
        hs = [s for s in ss if s["o"] == "h"]
        vs = [s for s in ss if s["o"] == "v"]
        if len(hs) < 2 or len(vs) < 2:
            continue
        xs = cluster_vals([s["p"] for s in vs])
        ys = cluster_vals([s["p"] for s in hs])
        if len(xs) < 2 or len(ys) < 2:
            continue
        X0, X1, Y0, Y1 = xs[0], xs[-1], ys[0], ys[-1]
        if X1 - X0 < 8 or Y1 - Y0 < 3:
            continue
        if (X1 - X0) * (Y1 - Y0) > 0.7 * page_w * page_h and len(xs) == 2 and len(ys) == 2:
            continue                                     # 쪽 테두리
        R, C = len(ys) - 1, len(xs) - 1
        right = [[covered(vs, "v", xs[c + 1], ys[r], ys[r + 1]) for c in range(C)] for r in range(R)]
        bottom = [[covered(hs, "h", ys[r + 1], xs[c], xs[c + 1]) for c in range(C)] for r in range(R)]
        # 병합: 칸 사이 선이 없으면 한 칸
        parent = {(r, c): (r, c) for r in range(R) for c in range(C)}

        def find(k):
            while parent[k] != k:
                parent[k] = parent[parent[k]]
                k = parent[k]
            return k
        for r in range(R):
            for c in range(C):
                if c + 1 < C and right[r][c][0] < 0.5:
                    parent[find((r, c))] = find((r, c + 1))
                if r + 1 < R and bottom[r][c][0] < 0.5:
                    parent[find((r, c))] = find((r + 1, c))
        comp = defaultdict(list)
        for k in parent:
            comp[find(k)].append(k)
        cells, ok = [], True
        for ks in comp.values():
            r0, r1 = min(k[0] for k in ks), max(k[0] for k in ks)
            c0, c1 = min(k[1] for k in ks), max(k[1] for k in ks)
            if (r1 - r0 + 1) * (c1 - c0 + 1) != len(ks):
                ok = False
                break
            cells.append({"r": r0, "c": c0, "rs": r1 - r0 + 1, "cs": c1 - c0 + 1})
        if not ok:                                         # 직사각형이 아닌 병합: 병합 없이 칸마다
            cells = [{"r": r, "c": c, "rs": 1, "cs": 1} for r in range(R) for c in range(C)]
        for cell in cells:
            r, c, rs, cs = cell["r"], cell["c"], cell["rs"], cell["cs"]
            cell["box"] = (xs[c], ys[r], xs[c + cs], ys[r + rs])

            def edge(o, p, a, b):
                cov, s = covered(vs if o == "v" else hs, o, p, a, b)
                if cov < 0.5 or s is None:
                    return {"type": "none"}
                return {"type": "dash" if s["dash"] else "solid", "width": r2(max(s["w"], 0.1)), "color": s["color"]}
            x0, y0, x1, y1 = cell["box"]
            cell["border"] = {"left": edge("v", x0, y0, y1), "right": edge("v", x1, y0, y1),
                              "top": edge("h", y0, x0, x1), "bottom": edge("h", y1, x0, x1)}
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            fl = [f for f in fills if f["x0"] - 0.5 <= cx <= f["x1"] + 0.5 and f["y0"] - 0.5 <= cy <= f["y1"] + 0.5
                  and (f["x1"] - f["x0"]) * (f["y1"] - f["y0"]) < 1.5 * (x1 - x0) * (y1 - y0) + 5]
            fl = [f for f in fl if f["color"] not in ("#FFFFFF",)]
            if fl:
                cell["fill"] = min(fl, key=lambda f: (f["x1"] - f["x0"]) * (f["y1"] - f["y0"]))["color"]
        tables.append({"xs": xs, "ys": ys, "cells": cells, "box": (X0, Y0, X1, Y1), "segs": g, "page": None})
        used.update(g)
    rest = [s for i, s in enumerate(segs) if i not in used]
    return tables, rest


# ============================================================================ 3. 줄 → 문단

def merge_visual(lines):
    """같은 높이에 있는 줄 조각을 한 줄로 (위 첨자·글꼴이 바뀌는 곳에서 PDF가 줄을 나눈 경우)"""
    lines = sorted(lines, key=lambda l: (l["base"], l["x0"]))
    out = []
    for l in lines:
        for v in reversed(out[-4:]):
            ov = min(v["y1"], l["y1"]) - max(v["y0"], l["y0"])
            h = min(v["y1"] - v["y0"], l["y1"] - l["y0"]) or 1
            if ov > 0.5 * h and (l["x0"] >= v["x1"] - 0.5 or l["x1"] <= v["x0"] + 0.5):
                merged = make_line(v["chars"] + l["chars"], v["page"])
                merged["eqs"] = v["eqs"] + l["eqs"]
                if v["size"] >= l["size"]:
                    merged["base"], merged["size"] = v["base"], v["size"]
                else:
                    merged["base"], merged["size"] = l["base"], l["size"]
                out[out.index(v)] = merged
                break
        else:
            out.append(l)
    return sorted(out, key=lambda l: l["base"])


def attach_eqs(lines, eqs, page):
    """수식 덩어리를 같은 높이의 줄에 붙임. 붙을 줄이 없으면 수식만 있는 줄"""
    for e in eqs:
        best, bd = None, 1e9
        for l in lines:
            if l["y0"] - 0.5 <= e["base"] <= l["y1"] + 0.5 or e["y0"] <= l["base"] <= e["y1"]:
                d = abs(l["base"] - e["base"])
                if d < bd:
                    best, bd = l, d
        if best is not None and bd < max(e["y1"] - e["y0"], 2.5):
            best["eqs"].append(e)
            best["x0"], best["x1"] = min(best["x0"], e["x0"]), max(best["x1"], e["x1"])
            best["y0"], best["y1"] = min(best["y0"], e["y0"]), max(best["y1"], e["y1"])
        else:
            lines.append({"page": page, "chars": [], "eqs": [e], "size": e["size"], "x0": e["x0"], "x1": e["x1"],
                          "y0": e["y0"], "y1": e["y1"], "base": e["base"]})
    return lines


def first_word_width(l):
    toks = sorted([(c["x0"], c["x1"], c["c"]) for c in l["chars"]] + [(e["x0"], e["x1"], "E") for e in l["eqs"]])
    x_start, x_end = None, None
    for x0, x1, c in toks:
        if not c.strip():
            if x_start is not None:
                break
            continue
        if x_start is None:
            x_start = x0
        elif x0 - x_end > 0.25 * l["size"] * PT:
            break
        x_end = x1
    return (x_end - x_start) if x_start is not None else 0


def pitch_of(pitches, size):
    """글자 크기의 보통 줄 간격(mm). 모르면 같은 비율(_pct)로"""
    if size in pitches:
        return pitches[size]
    return pitches.get("_pct", 1.6) * size * PT


def typical_pitch(lines, pairs=None):
    by = defaultdict(list)
    for a, b in (pairs if pairs is not None else zip(lines, lines[1:])):
        p = b["base"] - a["base"]
        s = max(a["size"], b["size"]) * PT
        if a["size"] == b["size"] and 0.95 * s < p < 2.6 * s:
            by[a["size"]].append(p)
    out = {k: statistics.median(v) for k, v in by.items()}
    ratios = [p / (k * PT) for k, v in by.items() for p in v]
    out["_pct"] = statistics.median(ratios) if ratios else 1.6
    return out


def group_paragraphs(lines, cl, cr, pitches):
    """한 단(또는 한 칸) 안의 줄 → 문단 목록"""
    paras, cur = [], []
    for l in lines:
        if not cur:
            cur = [l]
            continue
        a, b = cur[-1], l
        s = max(a["size"], b["size"]) * PT
        pitch = b["base"] - a["base"]
        typ = pitch_of(pitches, a["size"]) if a["size"] == b["size"] else pitch_of(pitches, max(a["size"], b["size"]))
        txt = line_text(b)
        # 두 줄의 오른쪽 끝이 같으면(양쪽 정렬 블록) 그 끝이 문단 끝. 양쪽을 들여쓴 문단은 단 끝보다 안쪽
        edge = max(a["x1"], b["x1"]) if abs(a["x1"] - b["x1"]) < 1.0 else cr
        brk = (pitch > typ * 1.3 + 0.3
               or abs(a["size"] - b["size"]) > 0.6
               or a["x1"] + first_word_width(b) + 0.6 * s < edge               # 앞 줄이 일찍 끝남 (다음 낱말이 들어갈 자리)
               or MARKER.match(txt) is not None
               or (len(cur) > 1 and abs(b["x0"] - a["x0"]) > 0.8 * s)
               or (len(cur) == 1 and b["x0"] > a["x0"] + 0.8 * s and a["x1"] < cr - 2 * s))
        if brk:
            paras.append(cur)
            cur = [l]
        else:
            cur.append(l)
    if cur:
        paras.append(cur)
    return paras


# ============================================================================ 4. 스타일

class Styles:
    def __init__(self):
        self.char, self.para, self.cell, self.shape = {}, {}, {}, {}

    def char_id(self, c):
        key = (c["font"], c["size"], c["bold"], c["italic"], c["color"], c["super"], c["underline"], c.get("spacing", 0))
        if key not in self.char:
            d = {"id": f"c{len(self.char) + 1}", "font": key[0], "size": key[1]}
            if key[7]:
                d["spacing"] = key[7]
            if key[2]:
                d["bold"] = True
            if key[3]:
                d["italic"] = True
            if key[4] not in ("#000000",):
                d["color"] = key[4]
            if key[5]:
                d["script"] = "super"
            if key[6]:
                d["underline"] = "solid"
            d["_pdf"] = Counter()
            d["_sample"] = ""
            self.char[key] = d
        return self.char[key]

    def para_id(self, d):
        key = json.dumps(d, sort_keys=True, ensure_ascii=False)
        if key not in self.para:
            self.para[key] = {"id": f"p{len(self.para) + 1}", **d}
        return self.para[key]["id"]

    def cell_id(self, d):
        key = json.dumps(d, sort_keys=True)
        if key not in self.cell:
            self.cell[key] = {"id": f"t{len(self.cell) + 1}", **d}
        return self.cell[key]["id"]

    def shape_id(self, d):
        key = json.dumps(d, sort_keys=True)
        if key not in self.shape:
            self.shape[key] = {"id": f"s{len(self.shape) + 1}", **d}
        return self.shape[key]["id"]

    def export(self):
        chars = []
        for d in self.char.values():
            chars.append({k: v for k, v in d.items() if not k.startswith("_")})
        out = {"char": chars, "para": list(self.para.values())}
        if self.cell:
            out["cell"] = list(self.cell.values())
        if self.shape:
            out["shape"] = list(self.shape.values())
        return out


def q(v, step):
    return round(round(v / step) * step, 2)


class Builder:
    def __init__(self, styles: Styles, eq_list: list):
        self.st = styles
        self.eqs = eq_list            # (page, eq) 순서대로. 번호 = 위치 + 1

    def items_of(self, lines):
        """문단의 줄들 → items (글자 조각·수식·탭). 줄 사이는 띄어쓰기 하나"""
        items = []

        def add_text(t, cs):
            if items and "text" in items[-1] and items[-1]["charStyle"] == cs:
                items[-1]["text"] += t
            else:
                items.append({"text": t, "charStyle": cs})

        last_cs = None
        for li, l in enumerate(lines):
            toks = [("c", c["x0"], c) for c in l["chars"]] + [("e", e["x0"], e) for e in l["eqs"]]
            toks.sort(key=lambda t: t[1])
            prev_x1, prev_space = None, True
            if li > 0 and items:
                prev_space = False
            for kind, x0, o in toks:
                s = l["size"] * PT
                gap = (x0 - prev_x1) if prev_x1 is not None else 0
                is_space = kind == "c" and not o["c"].strip()
                if prev_x1 is None and li > 0 and not is_space:
                    if items and "text" in items[-1] and not items[-1]["text"].endswith(" "):
                        items[-1]["text"] += " "
                    elif items and "text" not in items[-1] and last_cs:
                        add_text(" ", last_cs)
                elif prev_x1 is not None and not is_space and not prev_space:
                    if gap > 3.0 * s:
                        items.append({"control": "tab"})
                    elif gap > 0.22 * s:
                        if items and "text" in items[-1]:
                            items[-1]["text"] += " "
                        elif last_cs:
                            add_text(" ", last_cs)
                if kind == "c":
                    cs = self.st.char_id(o)
                    cs["_pdf"][o["pdf_font"]] += 1
                    if len(cs["_sample"]) < 20:
                        cs["_sample"] += o["c"]
                    last_cs = cs["id"]
                    if is_space and items and "text" in items[-1] and items[-1]["text"].endswith(" "):
                        pass
                    else:
                        add_text(o["c"] if not is_space else " ", cs["id"])
                    prev_space = is_space
                    if not is_space:
                        prev_x1 = o["x1"]
                    elif prev_x1 is not None:
                        prev_x1 = o["x1"]
                else:
                    if last_cs is None:
                        near = [c for c in l["chars"] if c["c"].strip()]
                        base = dict(near[0]) if near else {"font": DEFAULT_FONT, "size": o["size"], "bold": False,
                                                           "italic": False, "color": "#000000", "super": False,
                                                           "underline": False, "pdf_font": "HyhwpEQ", "c": ""}
                        base["underline"] = False
                        base["super"] = False
                        last_cs = self.st.char_id(base)["id"]
                    self.eqs.append(o)
                    o["no"] = len(self.eqs)
                    h = o["y1"] - o["y0"]
                    items.append({"equation": f"TODO_EQ_{o['no']}", "charStyle": last_cs,
                                  "width": r2(o["x1"] - o["x0"]), "height": r2(h),
                                  "baseline": int(round(min(100, max(0, (o["base"] - o["y0"]) / h * 100)))) if h > 0 else 85})
                    prev_x1, prev_space = o["x1"], False
        for it in items:
            if "text" in it:
                it["text"] = re.sub(r" {2,}", " ", it["text"])
        while items and "text" in items[-1] and not items[-1]["text"].strip():
            items.pop()
        if items and "text" in items[-1]:
            items[-1]["text"] = items[-1]["text"].rstrip()
        if items and "text" in items[0]:
            items[0]["text"] = items[0]["text"].lstrip()
            if not items[0]["text"]:
                items.pop(0)
        return items

    def para_style(self, lines, cl, cr, pitches, space_before_pt, center_ok=True):
        f = lines[0]
        s = f["size"] * PT
        width = cr - cl
        gl, gr = f["x0"] - cl, cr - f["x1"]
        if len(lines) == 1:
            if center_ok and gl > 1.5 * s and gr > 1.5 * s and abs(gl - gr) < max(1.5, 0.04 * width):
                align = "center"
            elif gr < 1.0 and gl > 0.25 * width:
                align = "right"
            else:
                align = "justify"
        else:
            body = lines[:-1]
            right_edge = max(l["x1"] for l in body)
            # 마지막 줄을 뺀 줄의 오른쪽 끝이 모두 같으면 양쪽 정렬 (양쪽 들여쓴 초록도 여기). 왼쪽 끝이 들쭉날쭉하고
            # 양옆 여백이 같으면 가운데
            flush = (len(body) >= 2 and all(right_edge - l["x1"] < 1.5 for l in body)) or all(cr - l["x1"] < 1.5 for l in body)
            if not flush and all(abs((l["x0"] - cl) - (cr - l["x1"])) < max(1.5, 0.04 * width) and l["x0"] - cl > s
                                 for l in lines):
                align = "center"
            elif flush:
                align = "justify"
            else:
                align = "left"
        d = {"align": align}
        if align == "justify" and len(lines) > 1:
            right = q(cr - max(l["x1"] for l in lines[:-1]), 0.5)
            if right >= 1:
                d["indentRight"] = right
        if align not in ("center", "right"):
            F = f["x0"] - cl
            O = min(l["x0"] for l in lines[1:]) - cl if len(lines) > 1 else F
            if O > F + 0.3:                       # 내어쓰기
                left, first = F, -(O - F)
            else:
                left, first = O, F - O
            left, first = q(max(left, 0), 0.5), q(first, 0.5)
            if left:
                d["indentLeft"] = left
            if first:
                d["indentFirst"] = first
        if len(lines) > 1:
            ps = [b["base"] - a["base"] for a, b in zip(lines, lines[1:])]
            pitch = statistics.median(ps)
        else:
            pitch = pitch_of(pitches, f["size"])
        # 줄 간격: 고정값(pt) = PDF 기준선 간격 (rule 3.17: 고정 20pt면 다음 줄이 정확히 20pt 아래).
        # 비율(%)은 글꼴에 따라 실제 간격이 조금씩 달라 줄마다 오차가 쌓여 쪽이 넘침. 문서의 보통 값과 3% 안이면 그 값으로 맞춤
        typ = pitch_of(pitches, f["size"])
        use = typ if abs(pitch - typ) < 0.03 * typ else pitch
        pt = round(min(4 * s, max(0.7 * s, use)) / PT, 1)
        d["lineSpacing"] = {"type": "fixed", "value": pt}
        if space_before_pt >= 1:
            d["spaceBefore"] = q(min(space_before_pt, 80), 1)
        d["_pitch"] = pitch
        return d


# ============================================================================ 5. 문서 전체

def build(pdf_path: Path, work: Path | None = None) -> tuple[dict, dict]:
    pdf = fitz.open(pdf_path)
    W, H = pdf[0].rect.width * PT, pdf[0].rect.height * PT
    pages = []
    for pno, page in enumerate(pdf, 1):
        lines, eq_chars = read_page(page, pno)
        segs, fills, others = read_drawings(page)
        tables, rest = detect_tables(segs, fills, W, H)
        for t in tables:
            t["page"] = pno
        images = []
        for im in page.get_image_info():
            x0, y0, x1, y1 = (v * PT for v in im["bbox"])
            x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, W), min(y1, H)
            if x1 - x0 > 3 and y1 - y0 > 3:
                images.append({"x0": x0, "y0": y0, "x1": x1, "y1": y1})
        eqs = cluster_eqs(eq_chars)
        for e in eqs:
            e["page"] = pno
        pages.append({"no": pno, "lines": lines, "eqs": eqs, "tables": tables, "segs": rest,
                      "fills": fills, "others": others, "images": images})

    # ---- 자간: 이어진 한글 두 글자 사이 거리(글자 크기 대비)로 PDF 글꼴·크기마다 추정. 한글 글자 폭 = 1em 기준
    adv = defaultdict(list)
    for p in pages:
        for l in p["lines"]:
            cs = l["chars"]
            for a, b in zip(cs, cs[1:]):
                if "가" <= a["c"] <= "힣" and "가" <= b["c"] <= "힣" and a["pdf_font"] == b["pdf_font"] and a["size"] == b["size"] \
                        and not a["hidden"] and not b["hidden"]:
                    adv[(a["pdf_font"], a["size"])].append((b["x0"] - a["x0"]) / (a["size"] * PT))
    spacing = {}
    for k, v in adv.items():
        if len(v) >= 3:
            m = statistics.median(v)
            sp = int(round((m - 1) * 100))
            spacing[k] = max(-50, min(50, sp)) if abs(sp) >= 3 else 0
    for p in pages:
        for l in p["lines"]:
            for c in l["chars"]:
                c["spacing"] = 0 if c["hidden"] else spacing.get((c["pdf_font"], c["size"]), 0)

    # ---- 머리말·꼬리말·쪽 번호: 쪽 위·아래 띠에서 여러 쪽에 반복되는 줄 (한 쪽 문서는 쪽 번호 모양만)
    def norm(t):
        return re.sub(r"\d+", "#", re.sub(r"\s+", "", t))
    band_top, band_bot = 0.12 * H, 0.90 * H
    seen = defaultdict(set)
    for p in pages:
        for l in p["lines"]:
            if l["y1"] < band_top or l["y0"] > band_bot:
                seen[norm(line_text(l))].add(p["no"])
    rep_min = 2 if len(pages) >= 2 else 99
    hf_lines = {"header": [], "footer": []}
    page_num = None
    for p in pages:
        keep = []
        for l in p["lines"]:
            t = norm(line_text(l))
            top = l["y1"] < band_top
            bot = l["y0"] > band_bot
            if (top or bot) and PAGE_NUM.match(t) and not l["eqs"]:
                cx = (l["x0"] + l["x1"]) / 2
                hpos = "left" if cx < W * 0.35 else "right" if cx > W * 0.65 else "center"
                page_num = page_num or {"position": f"{'top' if top else 'bottom'}-{hpos}",
                                        "side": "-" if "-" in t or "–" in t else "", "_y": (l["y0"], l["y1"])}
                continue
            if (top or bot) and len(seen[t]) >= rep_min:
                if p["no"] == min(seen[t]):
                    hf_lines["header" if top else "footer"].append(l)
                continue
            keep.append(l)
        p["lines"] = keep

    # ---- 표·그림 영역 안의 글자, 수식 나누기
    for p in pages:
        for t in p["tables"]:
            t["lines"], t["eqs"] = [], []
        for e in p["eqs"]:
            e["_in"] = None
        figs = figure_regions(p, W, H)
        p["figs"] = figs

        def inside(o, box, pad=0.3):
            cx, cy = (o["x0"] + o["x1"]) / 2, (o["y0"] + o["y1"]) / 2
            return box[0] - pad <= cx <= box[2] + pad and box[1] - pad <= cy <= box[3] + pad
        body = []
        for l in p["lines"]:
            tb = next((t for t in p["tables"] if inside(l, t["box"])), None)
            if tb is not None:
                tb["lines"].append(l)
            elif not any(inside(l, f["box"]) for f in figs):
                body.append(l)
        eqs = []
        for e in p["eqs"]:
            tb = next((t for t in p["tables"] if inside(e, t["box"])), None)
            if tb is not None:
                tb["eqs"].append(e)
            elif not any(inside(e, f["box"]) for f in figs):
                eqs.append(e)
        # 글자가 없는 1×1 표(빈 상자)는 표가 아니라 사각형 도형
        boxes = []
        for t in list(p["tables"]):
            if len(t["cells"]) == 1 and not t["lines"] and not t["eqs"]:
                p["tables"].remove(t)
                boxes.append(t)
        p["boxes"] = boxes
        # 줄 조각 합치기·수식 붙이기는 단을 나눈 뒤에 (같은 높이의 왼쪽·오른쪽 단 줄이 합쳐지지 않게)
        p["body"] = sorted(body, key=lambda l: l["base"])
        p["beqs"] = eqs
        for im in list(p["images"]):
            if any(inside(im, f["box"]) for f in figs):
                p["images"].remove(im)
                continue
            tb = next((t for t in p["tables"] if inside(im, t["box"])), None)
            if tb is not None:                       # 표 칸 안 그림 (사진 칸 등)
                tb.setdefault("images", []).append(im)
                p["images"].remove(im)

    # ---- 여백: 본문 글자 줄 기준 (표가 글자보다 넓을 수 있으므로 글자가 적을 때만 표 포함)
    xs0, xs1, ys0, ys1 = [], [], [], []
    for p in pages:
        for l in p["body"]:
            xs0.append(l["x0"])
            xs1.append(l["x1"])
            ys0.append(l["y0"])
            ys1.append(l["y1"])
        objs = [t["box"] for t in p["tables"]] + [(i["x0"], i["y0"], i["x1"], i["y1"]) for i in p["images"]] + \
            [f["box"] for f in p["figs"]]
        for b in objs:
            ys0.append(b[1])
            ys1.append(b[3])
            xs0.append(b[0])                 # 한글 표·그림은 보통 본문 폭 안에 만들어짐
            xs1.append(b[2])
    if not xs0:
        xs0, xs1, ys0, ys1 = [20], [W - 20], [20], [H - 20]
    L, R = max(min(xs0), 3), max(W - max(xs1), 3)
    T0, B1 = min(ys0), max(ys1)
    hdr = [l for l in hf_lines["header"]]
    ftr = [l for l in hf_lines["footer"]]
    pn_y = page_num.pop("_y") if page_num else None
    if hdr or (pn_y and pn_y[1] < band_top):
        hy = min([l["y0"] for l in hdr] + ([pn_y[0]] if pn_y and pn_y[1] < band_top else []))
        top = max(hy - 0.5, 3)
        header = max(T0 - top - 0.5, 3)
    else:
        header = r2(min(10.0, max(T0 * 0.5, 0)))
        top = max(T0 - header - 0.5, 0)
    if ftr or (pn_y and pn_y[0] > band_bot):
        fy = max([l["y1"] for l in ftr] + ([pn_y[1]] if pn_y and pn_y[0] > band_bot else []))
        bottom = max(H - fy - 0.5, 3)
        footer = 4.0                                     # 꼬리말 위치는 아래 여백으로 정해지므로 영역은 작게
    else:
        # 쪽마다 첫 문단에 쪽 나눔을 넣으므로 본문 영역을 아래로 넉넉히 넓혀도 위치는 그대로이고, 조금 넘쳐도 쪽이 밀리지 않음
        footer, bottom = 3.0, 3.0
    margin = {"top": r2(top), "bottom": r2(bottom), "left": r2(L), "right": r2(R), "header": r2(header),
              "footer": r2(footer)}
    body_top = top + header
    col_left, col_right = L, W - R

    styles = Styles()
    eq_list = []
    B = Builder(styles, eq_list)
    all_lines = [l for p in pages for l in p["body"]]
    pitches = typical_pitch(sorted(all_lines, key=lambda l: (l["page"], l["base"])))
    # 표 칸 안 줄 간격은 본문과 따로 (칸은 보통 촘촘함). 모르면 본문 비율과 1.3 중 작은 값
    pairs = []
    for p in pages:
        for t in p["tables"]:
            for cell in t["cells"]:
                x0, y0, x1, y1 = cell["box"]
                ls = sorted([l for l in t["lines"] if x0 <= (l["x0"] + l["x1"]) / 2 <= x1 and y0 <= (l["y0"] + l["y1"]) / 2 <= y1],
                            key=lambda l: l["base"])
                pairs += list(zip(ls, ls[1:]))
    cell_pitches = typical_pitch([], pairs)
    if not pairs:
        cell_pitches["_pct"] = min(pitches["_pct"], 1.3)

    # ---- 쪽마다 단 나누기 → 블록 순서
    sections = []          # [{"cols": (count, gap, line), "paras": []}]

    def section(cols):
        if not sections or sections[-1]["cols"] != cols:
            sections.append({"cols": cols, "paras": []})
        return sections[-1]["paras"]

    notes_tables = []
    for p in pages:
        body = p["body"]
        # 2단 판정: 가운데 긴 세로선(단 구분선)이 있거나, 줄·표·그림이 가운데를 넘지 않고 양쪽에 고루 있으면
        elems = [(l["x0"], l["y0"], l["x1"], l["y1"]) for l in body] + [t["box"] for t in p["tables"]] + \
            [(i["x0"], i["y0"], i["x1"], i["y1"]) for i in p["images"]] + [f["box"] for f in p["figs"]]
        div_seg = None
        for sg in p["segs"]:
            if sg["o"] == "v" and abs(sg["p"] - (col_left + col_right) / 2) < 0.12 * (col_right - col_left) \
                    and sg["b"] - sg["a"] > 0.35 * H:
                div_seg = sg if div_seg is None or sg["b"] - sg["a"] > div_seg["b"] - div_seg["a"] else div_seg
        mid = div_seg["p"] if div_seg else (col_left + col_right) / 2
        left = [e for e in elems if e[2] < mid + 1]
        right = [e for e in elems if e[0] > mid - 1]
        if div_seg:
            two = len(left) >= 1 and len(right) >= 1
        else:
            bw = col_right - col_left
            lw = [e[2] - e[0] for e in left]
            rw = [e[2] - e[0] for e in right]
            side_top = min([e[1] for e in left + right], default=0)
            crossing = [e for e in elems if e[0] < mid - 2 and e[2] > mid + 2 and e[1] > side_top]
            two = (len(left) >= 3 and len(right) >= 3 and len(left) + len(right) >= 0.6 * len(elems)
                   and ((statistics.median(lw) > 0.3 * bw and statistics.median(rw) > 0.3 * bw)   # 단 폭만큼 긴 줄이 양쪽에
                        or (not crossing and len(left) >= 5 and len(right) >= 5)))             # 가운데를 가로지르는 것이 없음
        blocks_full, cols = [], [[], []]
        divider = None
        if two:
            le = sorted(e[2] for e in left)[int(0.9 * (len(left) - 1))]
            rs = min(e[0] for e in right)
            if div_seg:
                le, rs = min(le, div_seg["p"] - 1), max(rs, div_seg["p"] + 1)
            gap = max(rs - le, 2)
            col_y0 = min(e[1] for e in left + right if e[0] > mid - 1 or e[2] < mid + 1)
            if div_seg:                          # 구분선이 시작하는 곳부터 단 영역 (그 위 제목·머리 부분은 1단)
                col_y0 = div_seg["a"]
            cw = (col_right - col_left - gap) / 2
            bounds = [(col_left, col_left + cw), (col_left + cw + gap, col_right)]
            if div_seg:
                divider = {"type": "dash" if div_seg["dash"] else "solid", "width": r2(max(div_seg["w"], 0.1)),
                           "color": div_seg["color"]}
                p["segs"].remove(div_seg)
            gap = r2(gap)
        else:
            gap, col_y0 = None, None
            bounds = [(col_left, col_right)]

        def place(y0, x0, x1, blk):
            if not two:
                cols[0].append(blk)
            elif y0 < col_y0 - 0.5 or (x0 < mid - 5 and x1 > mid + 5 and blk[0] != "line"):
                if y0 < col_y0 - 0.5:
                    blocks_full.append(blk)
                else:
                    cols[0].append(blk)
            else:
                cols[0 if (x0 + x1) / 2 < mid else 1].append(blk)
        for l in body:
            place(l["y0"], l["x0"], l["x1"], ("line", l["y0"], l))
        for e in p["beqs"]:
            place(e["y0"], e["x0"], e["x1"], ("eq", e["y0"], e))
        for t in p["tables"]:
            place(t["box"][1], t["box"][0], t["box"][2], ("table", t["box"][1], t))
        for im in p["images"]:
            place(im["y0"], im["x0"], im["x1"], ("image", im["y0"], im))
        for f in p["figs"]:
            place(f["box"][1], f["box"][0], f["box"][2], ("image", f["box"][1],
                                                         {"x0": f["box"][0], "y0": f["box"][1], "x1": f["box"][2], "y1": f["box"][3]}))
        first_on_page = True
        state = ("top", body_top)
        region = None
        groups = []
        if blocks_full or not two:
            groups.append(((1, None, None), blocks_full if two else cols[0], [(col_left, col_right)], False))
        if two:
            groups.append(((2, gap, json.dumps(divider) if divider else None), cols[0], [bounds[0]], False))
            groups.append(((2, gap, json.dumps(divider) if divider else None), cols[1], [bounds[1]], True))
        for cfg, blocks, (bnd,), colbreak in groups:
            if not blocks:
                continue
            paras = section(cfg)
            if cfg[0] == 2:                      # 두 단은 같은 높이(단 영역 맨 위)에서 시작
                if region is None:
                    region = ("top", next_top(state))
                state = region
            out, state = layout_blocks(B, blocks, bnd[0], bnd[1], pitches, state, p["no"], notes_tables, cell_pitches)
            if not out:
                continue
            if first_on_page and p["no"] > 1:
                out[0]["pageBreakBefore"] = True
            elif colbreak:
                out[0]["columnBreakBefore"] = True
            first_on_page = False
            paras.extend(out)
        # 도형: 그 쪽 첫 문단에 고정 위치로
        shapes = shape_items(p, styles, W, H)
        if shapes:
            anchor = None
            for sec in sections:
                for para in sec["paras"]:
                    if para.get("_page") == p["no"]:
                        anchor = para
                        break
                if anchor:
                    break
            if anchor is None:
                anchor = {"paraStyle": B.st.para_id({"align": "justify"}), "items": [], "_page": p["no"]}
                section((1, None, None)).append(anchor)
            anchor["items"].extend(shapes)

    # ---- 머리말·꼬리말
    def hf(lines_):
        if not lines_:
            return None
        ls = sorted(merge_visual(lines_), key=lambda l: l["base"])
        out = []
        for grp in group_paragraphs(ls, col_left, col_right, pitches):
            d = B.para_style(grp, col_left, col_right, pitches, 0)
            d.pop("_pitch", None)
            out.append({"paraStyle": B.st.para_id(d), "items": B.items_of(grp)})
        return [{"apply": "both", "paragraphs": out}]

    doc = {"version": "0.3",
           "page": {"width": r2(W), "height": r2(H), "margin": margin},
           "styles": None,
           "sections": []}
    for sec in sections:
        cnt, gap, line = sec["cols"]
        s = {"columns": {"count": cnt}}
        if cnt > 1:
            s["columns"]["gap"] = gap
            if line:
                s["columns"]["line"] = json.loads(line)
        for para in sec["paras"]:
            para.pop("_page", None)
        s["paragraphs"] = sec["paras"]
        doc["sections"].append(s)
    h = hf(hf_lines["header"])
    f = hf(hf_lines["footer"])
    if h:
        doc["headers"] = h
    if f:
        doc["footers"] = f
    if page_num:
        doc["pageNumber"] = page_num
    doc["styles"] = styles.export()
    if not doc["sections"] or not any(s["paragraphs"] for s in doc["sections"]):
        doc["sections"] = [{"paragraphs": [{"paraStyle": styles.para_id({"align": "justify"}), "items": []}]}]
        doc["styles"] = styles.export()
    if not doc["styles"]["char"]:
        doc["styles"]["char"] = [{"id": "c1", "font": DEFAULT_FONT, "size": 10}]
    info = {"pages": len(pages), "equations": len(eq_list), "tables": notes_tables,
            "char_styles": [{"id": d["id"], "font": d["font"], "size": d["size"], "pdf_fonts": dict(d["_pdf"]),
                             "sample": d["_sample"]} for d in styles.char.values()],
            "columns": [s["columns"].get("count", 1) for s in doc["sections"]]}
    if work is not None:
        info["eq_sheets"] = eq_sheets(pdf, eq_list, work)
    pdf.close()
    return doc, info


def next_top(state):
    """다음 줄 상자가 시작하는 y (mm). 한글 줄 배치: 줄 상자 높이 = 글자 크기, 기준선 = 85%,
    줄 사이 간격 = 크기 × (줄 간격% − 100)이 줄 아래에 붙음 (hwpx xml rule 3.6, 3.17)"""
    kind = state[0]
    if kind == "top":
        return state[1]
    if kind == "text":
        _, base, s, pct = state
        return base + 0.15 * s + s * (pct - 100) / 100
    return state[1]


def line_pct(d, size_pt):
    """문단 모양의 줄 간격을 그 글자 크기 대비 %로 (고정값이면 pt ÷ 크기)"""
    ls = d.get("lineSpacing", {})
    if ls.get("type") == "fixed":
        return ls["value"] / size_pt * 100
    return ls.get("value", 160)


def space_before(first_base, size_mm, state):
    """문단 첫 줄 기준선이 first_base에 오도록 하는 문단 위 간격(pt)"""
    return max(first_base - 0.85 * size_mm - next_top(state), 0) / PT


def layout_blocks(B, blocks, cl, cr, pitches, state, pno, notes_tables, cell_pitches=None):
    """한 단의 블록(줄·표·그림)을 위에서부터 문단으로. 글자 옆에 나란히 있는 그림은 흐름에 넣지 않고 고정 위치로"""
    vis = attach_eqs(merge_visual([b[2] for b in blocks if b[0] == "line"]), [b[2] for b in blocks if b[0] == "eq"], pno)
    blocks = [b for b in blocks if b[0] not in ("line", "eq")] + [("line", l["y0"], l) for l in vis]
    blocks.sort(key=lambda b: b[1])
    floats = []
    texts = [b[2] for b in blocks if b[0] == "line"] + [{"x0": b[2]["box"][0], "y0": b[2]["box"][1], "x1": b[2]["box"][2],
                                                         "y1": b[2]["box"][3]} for b in blocks if b[0] == "table"]
    keep = []
    for b in blocks:
        if b[0] == "image":
            o = b[2]
            # 같은 높이에 글자 줄·표가 있으면(옆이든 겹치든) 흐름에 넣지 않고 띄움
            side = [t for t in texts if min(t["y1"], o["y1"]) - max(t["y0"], o["y0"]) > 0.3 * min(t["y1"] - t["y0"], o["y1"] - o["y0"])]
            if side:
                w, h = o["x1"] - o["x0"], o["y1"] - o["y0"]
                floats.append({"image": {"src": f"crop:p{pno}:{r2(o['x0'])},{r2(o['y0'])},{r2(w)},{r2(h)}",
                                         "width": r2(w), "height": r2(h),
                                         "placement": {"mode": "fixed", "relTo": "paper", "wrap": "in_front",
                                                       "x": r2(o["x0"]), "y": r2(o["y0"])}}})
                continue
        keep.append(b)
    blocks = keep
    out = []
    i = 0
    while i < len(blocks):
        kind = blocks[i][0]
        if kind == "line":
            run = []
            while i < len(blocks) and blocks[i][0] == "line":
                run.append(blocks[i][2])
                i += 1
            for grp in group_paragraphs(run, cl, cr, pitches):
                f, last = grp[0], grp[-1]
                d = B.para_style(grp, cl, cr, pitches, space_before(f["base"], f["size"] * PT, state))
                d.pop("_pitch", None)
                out.append({"paraStyle": B.st.para_id(d), "items": B.items_of(grp), "_page": pno})
                state = ("text", last["base"], last["size"] * PT, line_pct(d, last["size"]))
        else:
            _, y0, o = blocks[i]
            i += 1
            if kind == "table":
                item = table_item(B, o, cell_pitches or pitches)
                box = o["box"]
                notes_tables.append({"page": pno, "rows": len(o["ys"]) - 1, "cols": len(o["xs"]) - 1,
                                     "bbox": [r2(v) for v in box]})
            else:
                # 같은 높이에 나란히 놓인 그림들은 한 문단에 옆으로 (제목 글자를 그림 여러 개로 넣은 경우 등)
                row = [o]
                while i < len(blocks) and blocks[i][0] == "image":
                    nb = blocks[i][2]
                    if min(nb["y1"], o["y1"]) - max(nb["y0"], o["y0"]) > 0.5 * min(nb["y1"] - nb["y0"], o["y1"] - o["y0"]):
                        row.append(nb)
                        i += 1
                    else:
                        break
                row.sort(key=lambda r: r["x0"])
                box = (row[0]["x0"], min(r["y0"] for r in row), max(r["x1"] for r in row), max(r["y1"] for r in row))
                items_ = []
                for r in row:
                    w, h = r["x1"] - r["x0"], r["y1"] - r["y0"]
                    items_.append({"image": {"src": f"crop:p{pno}:{r2(r['x0'])},{r2(r['y0'])},{r2(w)},{r2(h)}",
                                             "width": r2(w), "height": r2(h), "placement": {"mode": "inline"}}})
                item = items_[0] if len(items_) == 1 else items_
            gl, gr = box[0] - cl, cr - box[2]
            align = "center" if abs(gl - gr) < 2 and gl > 1 else "right" if gr < 1 and gl > 5 else "left"
            d = {"align": align}
            if align == "left" and gl > 0.5:
                d["indentLeft"] = q(gl, 0.5)
            # 글자처럼 취급한 표는 바깥 여백(위·아래 1mm)을 더한 높이로 한 줄을 차지 (rule 3.11)
            om = 1.0 if kind == "table" else 0.0
            extra = box[1] - om - next_top(state)
            if extra / PT >= 1:
                d["spaceBefore"] = q(min(extra / PT, 200), 1)
            d["lineSpacing"] = {"type": "percent", "value": 100}
            out.append({"paraStyle": B.st.para_id(d), "items": item if isinstance(item, list) else [item], "_page": pno})
            state = ("obj", box[3] + om)
    if floats:
        if not out:
            out.append({"paraStyle": B.st.para_id({"align": "justify"}), "items": [], "_page": pno})
        out[0]["items"].extend(floats)
    return out, state


def table_item(B, t, pitches):
    xs, ys = t["xs"], t["ys"]
    rows = [{"cells": []} for _ in range(len(ys) - 1)]
    for cell in sorted(t["cells"], key=lambda c: (c["r"], c["c"])):
        x0, y0, x1, y1 = cell["box"]
        cx = lambda o: (o["x0"] + o["x1"]) / 2
        cy = lambda o: (o["y0"] + o["y1"]) / 2
        lines = [l for l in t["lines"] if x0 <= cx(l) <= x1 and y0 <= cy(l) <= y1]
        eqs = [e for e in t["eqs"] if x0 <= cx(e) <= x1 and y0 <= cy(e) <= y1]
        lines = attach_eqs(merge_visual(lines), eqs, lines[0]["page"] if lines else 0)
        lines.sort(key=lambda l: l["base"])
        # 안쪽 여백: 기본 좌우 1.8·위아래 0.5mm (rule 3.11). 글자가 칸 가장자리에 더 붙어 있으면 그만큼 줄임
        pad = {}
        if lines:
            gl = min(l["x0"] for l in lines) - x0
            gr = x1 - max(l["x1"] for l in lines)
            gt = min(l["base"] - 0.85 * l["size"] * PT for l in lines) - y0
            gb = y1 - max(l["base"] + 0.15 * l["size"] * PT for l in lines)
            if gl < 1.8:
                pad["left"] = r2(max(gl - 0.2, 0))
            if gr < 1.8:
                pad["right"] = r2(max(gr - 0.2, 0))
            if gt < 0.5:
                pad["top"] = r2(max(gt, 0))
            if gb < 0.5:
                pad["bottom"] = r2(max(gb, 0))
        il, ir_ = x0 + pad.get("left", 1.8), x1 - pad.get("right", 1.8)
        paras = []
        state = None
        for grp in group_paragraphs(lines, il, ir_, pitches):
            f, last = grp[0], grp[-1]
            sb = 0 if state is None else space_before(f["base"], f["size"] * PT, state)
            d = B.para_style(grp, il, ir_, pitches, sb)
            d.pop("_pitch", None)
            paras.append({"paraStyle": B.st.para_id(d), "items": B.items_of(grp)})
            state = ("text", last["base"], last["size"] * PT, line_pct(d, last["size"]))
        for im in t.get("images", []):
            if x0 - 0.5 <= (im["x0"] + im["x1"]) / 2 <= x1 + 0.5 and y0 - 0.5 <= (im["y0"] + im["y1"]) / 2 <= y1 + 0.5:
                w, h = min(im["x1"] - im["x0"], x1 - x0 - 0.5), min(im["y1"] - im["y0"], y1 - y0 - 0.5)
                pg = lines[0]["page"] if lines else t.get("page", 1)
                it = {"image": {"src": f"crop:p{pg}:{r2(im['x0'])},{r2(im['y0'])},{r2(im['x1'] - im['x0'])},{r2(im['y1'] - im['y0'])}",
                                "width": r2(w), "height": r2(h), "placement": {"mode": "inline"}}}
                para = {"paraStyle": B.st.para_id({"align": "center", "lineSpacing": {"type": "percent", "value": 100}}),
                        "items": [it]}
                if lines and im["y0"] > max(l["y1"] for l in lines):
                    paras.append(para)
                else:
                    paras.insert(0, para)
        if not paras:
            paras = [{"paraStyle": B.st.para_id({"align": "justify"}), "items": []}]
        cs = {k: v for k, v in cell["border"].items()}
        if pad:
            cs["padding"] = {k: pad.get(k, d) for k, d in (("left", 1.8), ("right", 1.8), ("top", 0.5), ("bottom", 0.5))}
        if cell.get("fill"):
            cs["fill"] = cell["fill"]
        if lines:
            ty, by = min(l["y0"] for l in lines) - y0, y1 - max(l["y1"] for l in lines)
            if abs(ty - by) > 1.5:
                cs["vAlign"] = "top" if ty < by else "bottom"
        c = {"cellStyle": B.st.cell_id(cs), "paragraphs": paras}
        if cell["rs"] > 1:
            c["rowSpan"] = cell["rs"]
        if cell["cs"] > 1:
            c["colSpan"] = cell["cs"]
        rows[cell["r"]]["cells"].append(c)
    return {"table": {"placement": {"mode": "inline"},
                      "colWidths": [r2(b - a) for a, b in zip(xs, xs[1:])],
                      "rowHeights": [r2(b - a) for a, b in zip(ys, ys[1:])],
                      "rows": rows}}


def figure_regions(p, W, H):
    """표가 아닌 벡터 그림(곡선·많은 선)이 모인 곳 → 그림으로 잘라 넣을 영역"""
    boxes = [(o["x0"], o["y0"], o["x1"], o["y1"]) for o in p["others"]]
    curvy = [o["curve"] or o["n"] >= 3 for o in p["others"]]
    # 표에 쓰이지 않은 짧은 선들도 그림의 일부일 수 있음
    for s in p["segs"]:
        if s["b"] - s["a"] < 40 and not s["rect"]:
            boxes.append(seg_box(s))
            curvy.append(False)
    figs = []
    for g in components(boxes, 1.5):
        if not any(curvy[i] for i in g):
            continue
        x0 = min(boxes[i][0] for i in g)
        y0 = min(boxes[i][1] for i in g)
        x1 = max(boxes[i][2] for i in g)
        y1 = max(boxes[i][3] for i in g)
        if x1 - x0 < 8 or y1 - y0 < 6 or (x1 - x0) * (y1 - y0) > 0.6 * W * H:
            continue
        if any(touch((x0, y0, x1, y1), t["box"], -0.5) for t in p["tables"]):
            continue
        figs.append({"box": (x0 - 1, y0 - 1, x1 + 1, y1 + 1), "members": g})
    # 그림 영역에 쓰인 선은 도형에서 뺌
    used = set()
    nseg0 = len(p["others"])
    for f in figs:
        for i in f["members"]:
            if i >= nseg0:
                used.add(i - nseg0)
    short = [s for s in p["segs"] if s["b"] - s["a"] < 40 and not s["rect"]]
    drop = {id(short[i]) for i in used if i < len(short)}
    p["segs"] = [s for s in p["segs"] if id(s) not in drop]
    return figs


def shape_items(p, styles, W, H):
    """표·그림에 안 쓰인 선 → 선 도형, 글자 없는 상자 → 사각형 도형 (종이 기준 고정 위치)"""
    items = []
    lines_y = [(l["x0"], l["x1"], l["base"]) for l in p["body"]]
    for s in p["segs"]:
        if s["rect"]:
            continue
        if s["b"] - s["a"] < 3:
            continue
        x0, y0, x1, y1 = seg_box(s)
        # 글자 바로 아래 짧은 가로선 = 밑줄 → 도형으로 넣지 않음
        if s["o"] == "h" and any(a - 1 <= x0 and x1 <= b + 1 and 0 <= y0 - base <= 1.8 for a, b, base in lines_y):
            continue
        sid = styles.shape_id({"line": {"type": "dash" if s["dash"] else "solid", "width": r2(max(s["w"], 0.1)),
                                        "color": s["color"]}})
        items.append({"shape": {"kind": "line", "placement": {"mode": "fixed", "relTo": "paper", "x": r2(x0), "y": r2(y0)},
                                "start": [r2(x0), r2(y0)], "end": [r2(x1), r2(y1)], "shapeStyle": sid}})
    for t in p.get("boxes", []):
        x0, y0, x1, y1 = t["box"]
        if (x1 - x0) * (y1 - y0) > 0.6 * W * H:
            continue
        b = t["cells"][0]["border"]["top"]
        line = {"type": b.get("type", "solid") if b.get("type") != "none" else "solid", "width": b.get("width", 0.12),
                "color": b.get("color", "#000000")}
        d = {"line": line}
        if t["cells"][0].get("fill"):
            d["fill"] = t["cells"][0]["fill"]
        sid = styles.shape_id(d)
        items.append({"shape": {"kind": "rect", "placement": {"mode": "fixed", "relTo": "paper", "x": r2(x0), "y": r2(y0)},
                                "width": r2(x1 - x0), "height": r2(y1 - y0), "shapeStyle": sid}})
    return items


def eq_sheets(pdf, eq_list, work: Path, per_sheet=12):
    """수식 덩어리를 크게 잘라 번호와 함께 한 장에 여러 개 (LLM이 read로 봄) → eq_sheet_k.jpg (흑백 JPEG, 모델 요청 크기를 줄이려고)"""
    files = []
    for k in range(0, len(eq_list), per_sheet):
        chunk = eq_list[k:k + per_sheet]
        out = fitz.open()
        width = 1000
        rows = []
        for e in chunk:
            pg = pdf[e["page"] - 1]
            clip = fitz.Rect((e["x0"] - 1) / PT, (e["y0"] - 1) / PT, (e["x1"] + 1) / PT, (e["y1"] + 1) / PT)
            zoom = min(6.0, max(2.0, 60 / max(clip.height, 1)))
            pix = pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip)
            w, h = pix.width, pix.height
            if w > width - 160:
                s = (width - 160) / w
                w, h = w * s, h * s
            rows.append((e, pix, w, h))
        height = sum(h + 24 for _, _, _, h in rows) + 20
        page = out.new_page(width=width, height=height)
        y = 10
        for e, pix, w, h in rows:
            page.insert_text((10, y + 18), f"EQ {e['no']}", fontsize=16)
            page.insert_image(fitz.Rect(140, y, 140 + w, y + h), pixmap=pix)
            page.draw_line((0, y + h + 12), (width, y + h + 12), color=(0.8, 0.8, 0.8), width=0.5)
            y += h + 24
        name = f"eq_sheet_{k // per_sheet + 1}.jpg"
        page.get_pixmap(dpi=72, colorspace=fitz.csGRAY).save(work / name, jpg_quality=80)
        files.append({"file": name, "equations": [e["no"] for e in chunk]})
        out.close()
    return files


def notes_md(info: dict) -> str:
    L = ["# ir.json 초안 안내 (draft.py가 PDF에서 규칙으로 만든 것)", ""]
    L.append(f"- 쪽 {info['pages']}개, 단 구성(section 순서) {info['columns']}, 수식 자리 {info['equations']}개, 표 {len(info['tables'])}개")
    if info["tables"]:
        L.append("- 표: " + "; ".join(f"{t['page']}쪽 {t['rows']}×{t['cols']} bbox {t['bbox']}" for t in info["tables"][:20]))
    if info.get("eq_sheets"):
        L.append("- 수식 그림: " + ", ".join(f"{s['file']}(EQ {s['equations'][0]}~{s['equations'][-1]})" for s in info["eq_sheets"]))
    L.append("")
    L.append("## 글자 모양 (charStyle) ← PDF 글꼴")
    for c in info["char_styles"]:
        pdf_fonts = ", ".join(f"{k}×{v}" for k, v in c["pdf_fonts"].items())
        L.append(f"- {c['id']}: {c['font']} {c['size']}pt ← PDF {pdf_fonts} · 예: \"{c['sample']}\"")
    return "\n".join(L) + "\n"


def write_draft(pdf_path: Path, work: Path) -> dict:
    doc, info = build(pdf_path, work)
    (work / "ir.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    (work / "draft_notes.md").write_text(notes_md(info), encoding="utf-8")
    return info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--work", required=True)
    a = ap.parse_args()
    work = Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    info = write_draft(Path(a.input), work)
    print(json.dumps({k: v for k, v in info.items() if k != "char_styles"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
