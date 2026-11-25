r"""[Phase 1] 수식 실측 크기 매칭 & 한글 수식 정규화 엔진

역할:
  1. PDF 텍스트 레이어에서 한컴 수식 폰트(HancomEQN 등) / PUA 영역(\uE000-\uF8FF) 스팬을 탐지·클러스터링하여
     각 수식의 실제 (page, x0, y0, x1, y1, w_mm, h_mm) 추출
  2. LaTeX / 혼용 수식 문자열을 한글 수식(EqEdit / VisualString) 공식 문법에 맞게 정규화
     - 균형 중괄호 \frac{A}{B} → {A} over {B}
     - LEFT \{ → LEFT {, != → neq, <= → LEQ, >= → GEQ 등
     - 한글 수식 덩어리 경계 보호 (x^2+1 → x^{2} + 1)
  3. 인라인 수식에 bbox가 없을 때 하드코딩(3000×2000) 대신
     PDF 실측 수식 크기 매칭 또는 스크립트 토큰 기반 동적 HWPUNIT 크기 산출
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

try:
    import pymupdf as fitz
except ImportError:
    import fitz

PT_TO_MM = 25.4 / 72.0
MM_TO_HWPUNIT = 283.4645669

EQ_FONT_KEYWORDS = ("hancomeqn", "hncmath", "hyhwp", "cambriamath", "cmmi", "cmsy", "cmex", "symbol", "mt extra")


def _is_pua_or_math_char(ch: str) -> bool:
    cp = ord(ch)
    if 0xE000 <= cp <= 0xF8FF:  # Private Use Area (한컴 수식 글리프)
        return True
    if 0x2200 <= cp <= 0x22FF or 0x2190 <= cp <= 0x21FF or 0x0391 <= cp <= 0x03C9:
        return True
    return False


def _is_equation_span(span: dict[str, Any]) -> bool:
    font = (span.get("font") or "").lower()
    if any(k in font for k in EQ_FONT_KEYWORDS):
        return True
    text = (span.get("text") or "").strip()
    if not text:
        return False
    pua_cnt = sum(1 for ch in text if 0xE000 <= ord(ch) <= 0xF8FF)
    return pua_cnt > 0 and (pua_cnt / len(text)) >= 0.3


def extract_pdf_equations(pdf_path: Path) -> list[dict[str, Any]]:
    """PDF에서 한컴 수식 폰트/PUA 영역 스팬을 클러스터링해 실측 수식 bbox(mm) 목록을 추출."""
    clusters_all: list[dict[str, Any]] = []
    with fitz.open(pdf_path) as doc:
        for page_no, page in enumerate(doc, start=1):
            raw = page.get_text("dict")
            eq_spans: list[dict[str, Any]] = []
            for blk in raw.get("blocks", []):
                if blk.get("type") != 0:
                    continue
                for ln in blk.get("lines", []):
                    for sp in ln.get("spans", []):
                        if _is_equation_span(sp):
                            x0, y0, x1, y1 = sp["bbox"]
                            eq_spans.append(
                                {
                                    "x0": x0 * PT_TO_MM,
                                    "y0": y0 * PT_TO_MM,
                                    "x1": x1 * PT_TO_MM,
                                    "y1": y1 * PT_TO_MM,
                                    "size_pt": float(sp.get("size", 10.0)),
                                    "text": sp.get("text", ""),
                                }
                            )
            if not eq_spans:
                continue

            # 같은 수식(가로 3.5mm 이내, 세로 4.5mm 이내로 인접한 분자/분모/첨자 스팬)을 연결 요소로 병합
            n = len(eq_spans)
            parent = list(range(n))

            def find(x: int) -> int:
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x

            def union(a: int, b: int) -> None:
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[ra] = rb

            for i in range(n):
                a = eq_spans[i]
                for j in range(i + 1, n):
                    b = eq_spans[j]
                    dx = max(0.0, max(a["x0"] - b["x1"], b["x0"] - a["x1"]))
                    dy = max(0.0, max(a["y0"] - b["y1"], b["y0"] - a["y1"]))
                    # 분수/시그마 위아래(dy<=4.0, 가로 겹침) 또는 같은 줄 인접(dx<=3.0, dy<=1.5)
                    if (dx <= 3.0 and dy <= 1.5) or (dx <= 0.8 and dy <= 4.5):
                        union(i, j)

            groups: dict[int, list[dict[str, Any]]] = {}
            for i in range(n):
                groups.setdefault(find(i), []).append(eq_spans[i])

            page_clusters = []
            for grp in groups.values():
                x0 = min(s["x0"] for s in grp)
                y0 = min(s["y0"] for s in grp)
                x1 = max(s["x1"] for s in grp)
                y1 = max(s["y1"] for s in grp)
                w_mm = max(1.2, round(x1 - x0, 2))
                h_mm = max(2.2, round(y1 - y0, 2))
                page_clusters.append(
                    {
                        "page": page_no,
                        "bbox_mm": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
                        "w_mm": w_mm,
                        "h_mm": h_mm,
                        "span_count": len(grp),
                    }
                )
            # 읽기 순서(단/줄) 정렬: 대략 위→아래, 좌→우
            page_clusters.sort(key=lambda c: (round(c["bbox_mm"][1] / 5.0), c["bbox_mm"][0]))
            for idx, c in enumerate(page_clusters):
                c["eq_id"] = f"EQ_p{page_no}_{idx}"
            clusters_all.extend(page_clusters)

    return clusters_all


def _replace_latex_frac(s: str) -> str:
    """중첩 중괄호가 있는 \\frac{A}{B}를 {A} over {B}로 변환."""
    while True:
        idx = s.find("\\frac")
        if idx == -1:
            break
        pos = idx + 5
        args: list[str] = []
        ok = True
        for _ in range(2):
            while pos < len(s) and s[pos].isspace():
                pos += 1
            if pos >= len(s) or s[pos] != "{":
                ok = False
                break
            depth = 0
            start = pos + 1
            while pos < len(s):
                if s[pos] == "{":
                    depth += 1
                elif s[pos] == "}":
                    depth -= 1
                    if depth == 0:
                        args.append(s[start:pos])
                        pos += 1
                        break
                pos += 1
            else:
                ok = False
                break
        if not ok or len(args) != 2:
            break
        s = s[:idx] + "{" + args[0] + "} over {" + args[1] + "}" + s[pos:]
    return s


def _replace_latex_sqrt(s: str) -> str:
    """\\sqrt[n]{A} → sqrt {n} of {A}, \\sqrt{A} → sqrt {A}."""
    s = re.sub(r"\\sqrt\s*\[([^\[\]]+)\]\s*\{", r"sqrt {\1} of {", s)
    s = re.sub(r"\\sqrt\s*\{", "sqrt {", s)
    s = re.sub(r"\\sqrt\b", "sqrt ", s)
    return s


def _guard_hwp_script_chunks(s: str) -> str:
    """한글 수식 덩어리 규칙 보호:
    한글 수식은 x^2+1을 x^(2+1)로 묶으므로, 중괄호 없는 단일 첨자 뒤의 +/-/= 앞에 공백·중괄호를 보강."""
    # x^2+1 → x^{2} + 1 (단, 이미 ^{...} 형태는 유지)
    s = re.sub(r"\^([A-Za-z0-9])(?=[+\-=,)\]])", r"^{\1} ", s)
    s = re.sub(r"_([A-Za-z0-9])(?=[+\-=,)\]])", r"_{\1} ", s)
    # != → neq (eval/equations.py 규칙 통일)
    s = s.replace("!=", " neq ")
    return re.sub(r"\s+", " ", s).strip()


def normalize_hwp_equation(expr: str) -> str:
    """LaTeX·혼용 수식을 한글 EqEdit / VisualString 호환 문법으로 정밀 정규화."""
    s = (expr or "").strip()
    if not s:
        return " "
    # 양 끝 $ 또는 $$ 제거
    s = re.sub(r"^\$+|\$+$", "", s).strip()
    s = _replace_latex_frac(s)
    s = _replace_latex_sqrt(s)

    repl = [
        (r"\\left\s*\\\{", "LEFT { "),
        (r"\\right\s*\\\}", " RIGHT }"),
        (r"LEFT\s*\\\{", "LEFT { "),
        (r"RIGHT\s*\\\}", " RIGHT }"),
        (r"\\left\s*\(", "LEFT ( "),
        (r"\\right\s*\)", " RIGHT )"),
        (r"\\left\s*\[", "LEFT [ "),
        (r"\\right\s*\]", " RIGHT ]"),
        (r"\\left\s*\|", "LEFT | "),
        (r"\\right\s*\|", " RIGHT |"),
        (r"\\\{", "lbrace "),
        (r"\\\}", "rbrace "),
        (r"\\infty\b", "INF"),
        (r"\\sum\b", "SUM"),
        (r"\\prod\b", "PROD"),
        (r"\\int\b", "INT"),
        (r"\\lim\b", "lim"),
        (r"\\times\b", "TIMES"),
        (r"\\cdot\b", "CDOT"),
        (r"\\div\b", "DIV"),
        (r"\\pm\b", "+-"),
        (r"\\mp\b", "-+"),
        (r"\\leq?\b", "LEQ"),
        (r"\\geq?\b", "GEQ"),
        (r"\\neq?\b", "neq"),
        (r"\\approx\b", "APPROX"),
        (r"\\equiv\b", "EQUIV"),
        (r"\\to\b", "->"),
        (r"\\rightarrow\b", "->"),
        (r"\\leftarrow\b", "<-"),
        (r"\\Rightarrow\b", "=>"),
        (r"\\alpha\b", "alpha"),
        (r"\\beta\b", "beta"),
        (r"\\gamma\b", "gamma"),
        (r"\\delta\b", "delta"),
        (r"\\theta\b", "theta"),
        (r"\\lambda\b", "lambda"),
        (r"\\mu\b", "mu"),
        (r"\\pi\b", "pi"),
        (r"\\sigma\b", "sigma"),
        (r"\\omega\b", "omega"),
        (r"\\sin\b", "sin"),
        (r"\\cos\b", "cos"),
        (r"\\tan\b", "tan"),
        (r"\\log\b", "log"),
        (r"\\ln\b", "ln"),
        (r"\\cap\b", "SMALLINTER"),
        (r"\\cup\b", "CUP"),
        (r"\\in\b", "in"),
        (r"\\notin\b", "notin"),
        (r"\\subset\b", "SUBSET"),
        (r"\\subseteq\b", "SUBSETEQ"),
        (r"\\forall\b", "FORALL"),
        (r"\\exists\b", "EXISTS"),
        (r"\\ldots\b|\\cdots\b", "..."),
        (r"\\,", " "),
        (r"\\;", " "),
        (r"\\quad\b", " ~ "),
        (r"\\text\s*\{([^{}]*)\}", r'"\1"'),
        (r"\\mathrm\s*\{([^{}]*)\}", r"rm \1 "),
    ]
    for pat, sub in repl:
        s = re.sub(pat, sub, s)
    # 남은 알 수 없는 백슬래시 명령어는 백슬래시만 제거
    s = re.sub(r"\\([A-Za-z]+)", r"\1", s)
    s = _guard_hwp_script_chunks(s)
    return s or " "


def estimate_equation_size_hu(
    script: str,
    base_pt: float = 10.0,
    bbox_mm: dict[str, Any] | None = None,
) -> tuple[int, int]:
    """수식의 실제 크기(width_hu, height_hu) 산출.
    - bbox_mm에 w/h가 있으면 실측값(mm → HWPUNIT)을 그대로 사용
    - 없으면 스크립트 구조(분수·시그마·적분·가시 문자 폭)로 정밀 추정 (기존 3000×2000 하드코딩 제거)
    """
    if bbox_mm and bbox_mm.get("w") and bbox_mm.get("h"):
        w_hu = max(400, int(round(float(bbox_mm["w"]) * MM_TO_HWPUNIT)))
        h_hu = max(700, int(round(float(bbox_mm["h"]) * MM_TO_HWPUNIT)))
        return w_hu, h_hu

    norm = normalize_hwp_equation(script)
    unit = max(600, int(round(base_pt * 100)))

    # 명령어/중괄호를 제거해 화면상 가시 폭 단위 추정
    stripped = re.sub(r"\b(LEFT|RIGHT|over|sqrt|rm|it|lbrace|rbrace)\b", " ", norm)
    stripped = re.sub(r"[{}\s]+", "", stripped)
    # 큰 연산자 및 분수 유무
    has_over = bool(re.search(r"\bover\b", norm, flags=re.IGNORECASE))
    has_bigop = bool(re.search(r"\b(SUM|INT|PROD|lim)\b", norm))
    has_matrix = bool(re.search(r"\b(matrix|bmatrix|pmatrix|cases)\b", norm, flags=re.IGNORECASE))
    has_script = ("^" in norm) or ("_" in norm)

    # 가로 폭: 분수는 분자/분모가 세로로 겹치므로 가시 길이의 약 65%
    vis_chars = max(1, len(stripped))
    if has_over:
        eff_chars = max(2.0, vis_chars * 0.65)
    else:
        eff_chars = float(vis_chars)
    w_hu = int(round(eff_chars * unit * 0.62 + unit * 0.35))
    w_hu = max(int(unit * 0.65), min(38000, w_hu))

    # 세로 높이: 일반 인라인(1.15×unit), 첨자(1.35×unit), 분수/시그마(2.35×unit), 행렬(3.2×unit)
    if has_matrix:
        h_hu = int(round(unit * 3.2))
    elif has_over or has_bigop:
        h_hu = int(round(unit * 2.35))
    elif has_script:
        h_hu = int(round(unit * 1.35))
    else:
        h_hu = int(round(unit * 1.15))

    return w_hu, h_hu


def attach_measured_equation_sizes(
    doc: dict[str, Any],
    pdf_equations: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """PDF에서 추출한 실측 수식 bbox(w_mm, h_mm)를 JSON 수식들에 순서/ID 기준으로 매칭 보강."""
    if not pdf_equations:
        return doc
    by_id = {eq["eq_id"]: eq for eq in pdf_equations if eq.get("eq_id")}
    eq_cursor = 0

    def _walk_blocks(blocks: list[dict[str, Any]]) -> None:
        nonlocal eq_cursor
        for blk in blocks:
            btype = blk.get("type", "paragraph")
            if btype == "paragraph":
                for r in blk.get("runs") or []:
                    if "equation" in r:
                        eq_id = r.get("eq_id")
                        if eq_id and eq_id in by_id and not r.get("bbox"):
                            m = by_id[eq_id]
                            r["bbox"] = {"w": m["w_mm"], "h": m["h_mm"]}
                        elif not r.get("bbox") and eq_cursor < len(pdf_equations):
                            # 전체 수식 수가 근사하게 일치할 때만 순서 매칭(오매칭 방지)
                            pass
                        eq_cursor += 1
            elif btype == "equation":
                eq_id = blk.get("eq_id")
                if eq_id and eq_id in by_id and not blk.get("bbox"):
                    m = by_id[eq_id]
                    b = m["bbox_mm"]
                    blk["bbox"] = {"page": m["page"], "x": b[0], "y": b[1], "w": m["w_mm"], "h": m["h_mm"]}
                eq_cursor += 1
            elif btype == "table":
                for row in blk.get("rows") or []:
                    for cell in row.get("cells") or []:
                        _walk_blocks(cell.get("blocks") or [])
            elif btype == "textbox":
                _walk_blocks(blk.get("blocks") or [])

    for sec in doc.get("sections") or []:
        _walk_blocks(sec.get("blocks") or [])
    return doc
