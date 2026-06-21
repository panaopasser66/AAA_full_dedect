"""合成数据测试：在已知 (x0, y, d10, d05) 处放入完整链式点对，确认 detector 能检出。

可用 pytest 运行，也可直接 ``python tests/test_three_position_detector_synthetic.py``。
"""
import sys
from pathlib import Path

import numpy as np

_SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from wafer_scanner.processing.defect_finder.chain_detector import (
    detect_three_position_chains,
)

# 真值
X0, Y = 40, 50
D10, D05 = 16, 8
D15 = D10 + D05  # 24
AMP = 30.0       # 点对幅度（远高于噪声）


def _blob(img, x, y, sign, amp=AMP, r=1):
    """在 (x, y) 处加一个小高斯斑点，sign=+1 白 / -1 黑。"""
    h, w = img.shape
    yy, xx = np.ogrid[max(0, y - 3):min(h, y + 4), max(0, x - 3):min(w, x + 4)]
    g = np.exp(-(((xx - x) ** 2 + (yy - y) ** 2) / (2.0 * r * r)))
    img[max(0, y - 3):min(h, y + 4), max(0, x - 3):min(w, x + 4)] += sign * amp * g


def _make_synthetic(seed=0):
    rng = np.random.default_rng(seed)
    H, W = 100, 150
    D10 = rng.normal(0, 1.0, (H, W)).astype(np.float32)
    D05 = rng.normal(0, 1.0, (H, W)).astype(np.float32)
    D15 = rng.normal(0, 1.0, (H, W)).astype(np.float32)

    # 极性 A：左负右正
    _blob(D10, X0, Y, -1)
    _blob(D10, X0 + D10g, Y, +1)
    _blob(D05, X0 + D10g, Y, -1)
    _blob(D05, X0 + D15g, Y, +1)
    _blob(D15, X0, Y, -1)
    _blob(D15, X0 + D15g, Y, +1)

    valid = np.ones((H, W), dtype=bool)
    return D10, D05, D15, valid


# 模块级常量别名（避免与局部变量混淆）
D10g, D05g, D15g = D10, D05, D15


def test_detects_synthetic_chain():
    d10, d05, d15, valid = _make_synthetic(seed=1)
    cands = detect_three_position_chains(
        d10, d05, d15, valid,
        expected_d10=16, expected_d05=8,
        d10_tolerance=4, d05_tolerance=3, y_tolerance=3,
        threshold_score=2.0, edge_margin=10, max_candidates=100,
    )
    assert len(cands) >= 1, "至少应检出一个候选"

    top = cands[0]
    assert abs(top["x0"] - X0) <= 3, f"x0 偏差过大: {top['x0']}"
    assert abs(top["y"] - Y) <= 3, f"y 偏差过大: {top['y']}"
    assert abs(top["d10"] - D10g) <= 2, f"d10 偏差过大: {top['d10']}"
    assert abs(top["d05"] - D05g) <= 2, f"d05 偏差过大: {top['d05']}"
    assert top["score"] > 2.0


def test_polarity_b_also_detected():
    # 反极性（左正右负）也应被检出
    rng = np.random.default_rng(2)
    H, W = 100, 150
    d10 = rng.normal(0, 1.0, (H, W)).astype(np.float32)
    d05 = rng.normal(0, 1.0, (H, W)).astype(np.float32)
    d15 = rng.normal(0, 1.0, (H, W)).astype(np.float32)
    _blob(d10, X0, Y, +1)
    _blob(d10, X0 + D10g, Y, -1)
    _blob(d05, X0 + D10g, Y, +1)
    _blob(d05, X0 + D15g, Y, -1)
    _blob(d15, X0, Y, +1)
    _blob(d15, X0 + D15g, Y, -1)
    valid = np.ones((H, W), dtype=bool)

    cands = detect_three_position_chains(
        d10, d05, d15, valid, edge_margin=10, threshold_score=2.0,
    )
    assert len(cands) >= 1
    top = cands[0]
    assert top["polarity"] == "pos-neg"
    assert abs(top["x0"] - X0) <= 3 and abs(top["y"] - Y) <= 3


def test_no_chain_no_detection():
    # 纯噪声不应大量误检（阈值之上应很少）
    rng = np.random.default_rng(3)
    H, W = 100, 150
    d10 = rng.normal(0, 1.0, (H, W)).astype(np.float32)
    d05 = rng.normal(0, 1.0, (H, W)).astype(np.float32)
    d15 = rng.normal(0, 1.0, (H, W)).astype(np.float32)
    valid = np.ones((H, W), dtype=bool)
    cands = detect_three_position_chains(
        d10, d05, d15, valid, edge_margin=10, threshold_score=2.0,
    )
    # 容忍极少量噪声造成的假阳性
    assert len(cands) <= 3, f"纯噪声误检过多: {len(cands)}"


def _run_all():
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} 个测试全部通过")


if __name__ == "__main__":
    _run_all()
