"""axis2 单行水平扫描规划。

固定 axis3（Y）高度 ``fixed_y_mm``，只沿 axis2（X）从 ``x_start`` 到 ``x_end``
按 ``step_x_mm`` 步距生成 view 列表。每个 view 是一对 (A, B) 的 base 坐标：
A 在 x、B 在 x + pair_shift_mm。

与完整网格扫描（scan_planner.make_grid）不同，本规划器只产出一行，
并且对越界做裁剪 + warning，确保 view 的 x 与 x+pair_shift 都落在 axis2 合法范围内。
"""
from __future__ import annotations

from typing import List, Dict

_EPS = 1e-9


def make_axis2_line_views(
    x_start_mm: float,
    x_end_mm: float,
    fixed_y_mm: float,
    step_x_mm: float,
    pair_shift_mm: float,
    axis_x_min_mm: float,
    axis_x_max_mm: float,
    axis_y_min_mm: float,
    axis_y_max_mm: float,
) -> List[Dict]:
    """生成 axis2 单行水平扫描的 view 列表。

    Parameters
    ----------
    x_start_mm, x_end_mm : float
        扫描行的起止 X（mm）。允许 start>end，会自动交换。
    fixed_y_mm : float
        固定的 Y 高度（mm）。必须在 [axis_y_min_mm, axis_y_max_mm] 内，否则抛 ValueError。
    step_x_mm : float
        X 步距（mm）。<=0 时视为单点（只在起点取一个 view）。
    pair_shift_mm : float
        A->B 的 X 微移（mm）。
    axis_x_min_mm, axis_x_max_mm : float
        axis2 合法范围。x 与 x+pair_shift 都必须落在该范围内。
    axis_y_min_mm, axis_y_max_mm : float
        axis3 合法范围，仅用于校验 fixed_y。

    Returns
    -------
    list of dict，每个元素::

        {"view_id": int, "stage_x": float, "stage_y": float,
         "x_index": int, "x_offset": float}

    Raises
    ------
    ValueError
        当 fixed_y_mm 超出 [axis_y_min_mm, axis_y_max_mm]。
    """
    x_start_mm = float(x_start_mm)
    x_end_mm = float(x_end_mm)
    fixed_y_mm = float(fixed_y_mm)
    step_x_mm = float(step_x_mm)
    pair_shift_mm = float(pair_shift_mm)
    axis_x_min_mm = float(axis_x_min_mm)
    axis_x_max_mm = float(axis_x_max_mm)
    axis_y_min_mm = float(axis_y_min_mm)
    axis_y_max_mm = float(axis_y_max_mm)

    # --- fixed_y 范围校验（硬错误，宁可中止也不扫错高度） ---
    if not (axis_y_min_mm - _EPS <= fixed_y_mm <= axis_y_max_mm + _EPS):
        raise ValueError(
            f"fixed_y_mm={fixed_y_mm:g} 超出 axis3 合法范围 "
            f"[{axis_y_min_mm:g}, {axis_y_max_mm:g}] mm。"
        )

    if x_end_mm < x_start_mm:
        print(f"[line_planner] warning: x_start({x_start_mm:g}) > x_end({x_end_mm:g})，已交换。")
        x_start_mm, x_end_mm = x_end_mm, x_start_mm

    # --- 裁剪 x 范围，使 x 与 x+pair_shift 都合法 ---
    # x 下限取 axis_x_min；上限取 (axis_x_max - pair_shift)，保证 B 也不越界。
    lo = axis_x_min_mm
    hi = axis_x_max_mm - pair_shift_mm
    clipped_start = max(x_start_mm, lo)
    clipped_end = min(x_end_mm, hi)

    if clipped_start > x_start_mm + _EPS:
        print(f"[line_planner] warning: x_start {x_start_mm:g} 越界，裁剪到 {clipped_start:g} mm "
              f"（axis_x_min={axis_x_min_mm:g}）。")
    if clipped_end < x_end_mm - _EPS:
        print(f"[line_planner] warning: x_end {x_end_mm:g} 越界，裁剪到 {clipped_end:g} mm "
              f"（axis_x_max - pair_shift = {hi:g}）。")

    if clipped_end < clipped_start - _EPS:
        print(f"[line_planner] warning: 裁剪后区间为空 "
              f"[{clipped_start:g}, {clipped_end:g}]，不生成任何 view。")
        return []

    xs = _line_positions(clipped_start, clipped_end, step_x_mm)

    views: List[Dict] = []
    for i, x in enumerate(xs):
        views.append({
            "view_id": i,
            "stage_x": round(x, 6),
            "stage_y": round(fixed_y_mm, 6),
            "x_index": i,
            "x_offset": round(x - clipped_start, 6),
        })
    return views


def _line_positions(lo: float, hi: float, step: float) -> List[float]:
    """[lo, hi] 上以 step 为步距的点，含起点；末点不超过 hi。

    与 scan_planner 不同：这里**不**强行补上 hi 端点，因为越界裁剪已经保证
    hi 是 B 不越界的硬上限，再补点可能落在网格之外，对单行扫描无意义。
    step<=0 或区间退化时只返回单点 lo。
    """
    if step <= 0 or hi - lo < _EPS:
        return [lo]
    n = int((hi - lo) / step + _EPS)  # 完整步数
    return [lo + i * step for i in range(n + 1)]
