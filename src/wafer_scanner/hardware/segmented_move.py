"""长距离移动分段工具。

底层 SMC600Controller 有 MAX_SINGLE_MOVE=5.0mm 的单次移动上限。扫描业务层
需要把一次较大的绝对移动切成若干个不超过 ``max_segment_mm`` 的小段依次执行。

本模块只做纯计算（给定当前位置/目标位置/分段步长，返回一串绝对路点），
不触碰任何硬件，便于单测。MockStage 与 SMC600StageAdapter 共用它。
"""
from __future__ import annotations

from typing import List

_EPS = 1e-9


def plan_segment_targets(
    current_mm: float,
    target_mm: float,
    max_segment_mm: float | None,
) -> List[float]:
    """把 current->target 的移动切成一串绝对路点。

    每个相邻路点之间的位移都 <= ``max_segment_mm``，最后一个路点恰好等于
    ``target_mm``。返回的列表只包含中间路点和终点，不包含起点 ``current_mm``。

    规则：
    * ``max_segment_mm`` 为 None 或 <=0：不分段，直接返回 ``[target_mm]``。
    * current == target：返回 ``[target_mm]``（仍发一次到位指令，语义不变）。

    例：plan_segment_targets(0, 20, 4.5) -> [4.5, 9.0, 13.5, 18.0, 20.0]
    """
    current_mm = float(current_mm)
    target_mm = float(target_mm)

    if max_segment_mm is None or float(max_segment_mm) <= 0:
        return [target_mm]

    seg = float(max_segment_mm)
    delta = target_mm - current_mm
    dist = abs(delta)
    if dist < _EPS:
        return [target_mm]

    sign = 1.0 if delta > 0 else -1.0
    n_full = int((dist - _EPS) // seg)  # 满段数量（不含可能的尾段）

    targets: List[float] = []
    for i in range(1, n_full + 1):
        targets.append(current_mm + sign * seg * i)
    # 末段：补到精确终点（避免浮点累加误差）。若最后一个满段已到终点则不重复。
    if not targets or abs(targets[-1] - target_mm) > _EPS:
        targets.append(target_mm)
    return targets
