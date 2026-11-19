"""M7 비텍스트 개체의 내용 유사도: 표 TEDS, 그림 SSIM, 선 끝점 거리

- 표 TEDS = 1 - 트리 편집 거리 / max(정답 노드 수, 예측 노드 수)
  트리: 표 → 행 → 칸(열 합침·행 합침 수 + 칸 글자). 칸끼리 바꾸는 비용은 합침 수가 같으면
  글자의 정규화 편집 거리(0~1), 다르면 1. 넣기·빼기는 1 (PubTabNet TEDS와 같은 방식)
- 그림 SSIM: 원본 렌더링(original.pdf)에서 구역만 잘라 흑백으로, 예측을 정답 크기로 맞춘 뒤 7×7 창 SSIM
- 선: 1 - min(1, 선 거리 / τ), 선 거리 = (시작점 거리 + 끝점 거리) / 2 (방향이 반대인 경우도 고려해 작은 쪽)
"""
import re
from functools import lru_cache


# ------------------------------------------------------------------ 표 TEDS

def _norm(s):
    return re.sub(r"\s+", " ", s or "").strip()


def _lev(a, b):
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


class Node:
    def __init__(self, tag, kids=(), span=None, text=""):
        self.tag, self.kids, self.span, self.text = tag, list(kids), span, text


def table_tree(els, table_eid):
    """hwpx_parse 요소 목록에서 표 하나의 트리"""
    by_parent = {}
    for e in els:
        by_parent.setdefault(e.parent, []).append(e)

    def text_of(eid):
        out = []
        for c in by_parent.get(eid, []):
            if c.kind == "paragraph":
                out.append(c.text)
            out.append(text_of(c.eid))
        return " ".join(x for x in out if x)

    rows = {}
    for c in by_parent.get(table_eid, []):
        if c.kind == "cell":
            g = c.geom
            rows.setdefault(g.get("row", 0), []).append(c)
    tr = []
    for r in sorted(rows):
        cells = sorted(rows[r], key=lambda c: c.geom.get("col", 0))
        tr.append(Node("tr", [Node("td", span=(c.geom.get("col_span", 1), c.geom.get("row_span", 1)),
                                    text=_norm(text_of(c.eid))) for c in cells]))
    return Node("table", tr)


def _postorder(root):
    nodes, lmld = [], []

    def walk(n):
        first = None
        for k in n.kids:
            f = walk(k)
            first = f if first is None else first
        nodes.append(n)
        idx = len(nodes) - 1
        lmld.append(first if first is not None else idx)
        return lmld[idx]
    walk(root)
    return nodes, lmld


def _rename(a, b):
    if a.tag != b.tag:
        return 1.0
    if a.tag != "td":
        return 0.0
    if a.span != b.span:
        return 1.0
    if not a.text and not b.text:
        return 0.0
    return _lev(a.text, b.text) / max(len(a.text), len(b.text))


def tree_edit_distance(t1, t2):
    """Zhang–Shasha 트리 편집 거리"""
    n1, l1 = _postorder(t1)
    n2, l2 = _postorder(t2)
    kr1 = sorted({max(i for i in range(len(n1)) if l1[i] == l) for l in set(l1)})
    kr2 = sorted({max(j for j in range(len(n2)) if l2[j] == l) for l in set(l2)})
    td = [[0.0] * len(n2) for _ in n1]
    for i in kr1:
        for j in kr2:
            li, lj = l1[i], l2[j]
            m, n = i - li + 2, j - lj + 2
            fd = [[0.0] * n for _ in range(m)]
            for a in range(1, m):
                fd[a][0] = fd[a - 1][0] + 1
            for b in range(1, n):
                fd[0][b] = fd[0][b - 1] + 1
            for a in range(1, m):
                for b in range(1, n):
                    x, y = li + a - 1, lj + b - 1
                    if l1[x] == li and l2[y] == lj:
                        fd[a][b] = min(fd[a - 1][b] + 1, fd[a][b - 1] + 1,
                                       fd[a - 1][b - 1] + _rename(n1[x], n2[y]))
                        td[x][y] = fd[a][b]
                    else:
                        fd[a][b] = min(fd[a - 1][b] + 1, fd[a][b - 1] + 1,
                                       fd[l1[x] - li][l2[y] - lj] + td[x][y])
    return td[-1][-1]


def _count(n):
    return 1 + sum(_count(k) for k in n.kids)


def teds(t1, t2):
    return 1.0 - tree_edit_distance(t1, t2) / max(_count(t1), _count(t2))


# ------------------------------------------------------------------ 그림 SSIM

def crop_gray(pdf_path, page_no, bbox_px, dpi_zone=300, dpi_out=150):
    """PDF의 한 쪽에서 구역(zones의 픽셀 좌표)만 잘라 흑백 배열로"""
    import numpy as np
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz
    s = 72.0 / dpi_zone
    with fitz.open(pdf_path) as doc:
        page = doc[page_no - 1]
        clip = fitz.Rect(*(v * s for v in bbox_px))
        pix = page.get_pixmap(clip=clip, dpi=dpi_out, colorspace=fitz.csGRAY)
        return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).astype(float)


def ssim(a, b, win=7):
    """두 흑백 배열의 SSIM (b를 a 크기로 맞춘 뒤, win×win 평균 창)"""
    import numpy as np
    from PIL import Image
    if a.size == 0 or b.size == 0:
        return 0.0
    if a.shape != b.shape:
        b = np.asarray(Image.fromarray(b.astype(np.uint8)).resize((a.shape[1], a.shape[0]), Image.BILINEAR),
                       dtype=float)
    if min(a.shape) < win:
        win = max(1, min(a.shape))

    def box(x):
        c = np.cumsum(np.cumsum(np.pad(x, ((1, 0), (1, 0))), 0), 1)
        return (c[win:, win:] - c[:-win, win:] - c[win:, :-win] + c[:-win, :-win]) / (win * win)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    ma, mb = box(a), box(b)
    va, vb = box(a * a) - ma ** 2, box(b * b) - mb ** 2
    cov = box(a * b) - ma * mb
    s = ((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma ** 2 + mb ** 2 + c1) * (va + vb + c2))
    return float(max(0.0, s.mean()))


# ------------------------------------------------------------------ 선

def line_sim(g_ends, p_ends, tau_mm):
    """g_ends, p_ends: [[x, y], [x, y]] (mm)"""
    def d(p, q):
        return ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) ** 0.5
    same = (d(g_ends[0], p_ends[0]) + d(g_ends[1], p_ends[1])) / 2
    flip = (d(g_ends[0], p_ends[1]) + d(g_ends[1], p_ends[0])) / 2
    dist = min(same, flip)
    return 1.0 - min(1.0, dist / tau_mm), dist
