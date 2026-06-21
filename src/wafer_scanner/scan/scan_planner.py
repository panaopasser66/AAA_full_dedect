"""扫描规划：把手动 teach 的矩形区域离散成 view 列表。

view 是扫描的基本单元，每个 view 对应一对 (A, B) 图像的 base 坐标。
坐标单位为 mm，与平台一致。
"""
from __future__ import annotations

from typing import List, Dict

_EPS = 1e-9


def _axis_positions(lo: float, hi: float, step: float) -> List[float]:
    """生成 [lo, hi] 区间上以 step 为步距的坐标点，含两端。

    step<=0 或 lo==hi 时只返回单点 lo。浮点用小 epsilon 兜底，
    保证 (0, 20, 10) 稳定得到 [0, 10, 20]。
    """
    lo = float(lo)
    hi = float(hi)
    step = float(step)
    if hi < lo:
        lo, hi = hi, lo
    if step <= 0 or hi - lo < _EPS:
        return [lo]
    n = int((hi - lo) / step + _EPS)  # 完整步数
    positions = [lo + i * step for i in range(n + 1)]
    # 若末点与 hi 还差不到一个步距（非整数倍），补上 hi。
    if hi - positions[-1] > _EPS:
        positions.append(hi)
    return positions


def make_grid(x_min: float, x_max: float, y_min: float, y_max: float,
              step_x: float, step_y: float) -> List[Dict]:
    """在矩形区域内按步距生成 view 列表（光栅顺序，逐行扫描）。

    Returns
    -------
    list of dict，每个元素至少包含::

        {"view_id": int, "x": float, "y": float}

    顺序：先固定 y（从 y_min 到 y_max），每行内 x 从 x_min 到 x_max。
    """
    xs = _axis_positions(x_min, x_max, step_x)
    ys = _axis_positions(y_min, y_max, step_y)

    views: List[Dict] = []
    view_id = 0
    for y in ys:
        for x in xs:
            views.append({"view_id": view_id, "x": round(x, 6), "y": round(y, 6)})
            view_id += 1
    return views
