"""内存模拟平台：用于代码机开发，不连接任何真实硬件。

提供与 SMC600StageAdapter 完全一致的接口，只在内存里维护 axis2 / axis3 的
当前位置，并打印移动日志。绝不触碰 LTSMC.dll 或控制卡。
"""
from __future__ import annotations

from wafer_scanner.hardware.segmented_move import plan_segment_targets


class MockStage:
    """纯内存运动平台，接口与 SMC600StageAdapter 对齐。"""

    def __init__(self, config: dict | None = None):
        self.config = config or {}
        stage_cfg = self.config.get("stage", {})
        self.allowed_axes = set(int(a) for a in stage_cfg.get("allowed_axes", [2, 3]))
        raw_limits = stage_cfg.get("max_single_move_mm", {}) or {}
        self.max_single_move_mm = {int(k): float(v) for k, v in raw_limits.items()}
        # 长距离移动分段步长（mm），与真实适配器一致。
        raw_seg = stage_cfg.get("safe_segment_mm", {}) or {}
        self.safe_segment_mm = {int(k): float(v) for k, v in raw_seg.items()}
        # 所有允许轴初始位置 0.0。
        self.positions = {axis: 0.0 for axis in self.allowed_axes}
        self._opened = False

    # ------------------------------------------------------------------ #
    def open(self):
        self._opened = True
        print(f"[MockStage] open（模拟），轴={sorted(self.allowed_axes)} 初始位置=0.0")

    def close(self):
        self._opened = False
        print("[MockStage] close（模拟）")

    # ------------------------------------------------------------------ #
    def _check_axis(self, axis: int) -> int:
        axis = int(axis)
        if axis not in self.allowed_axes:
            raise ValueError(
                f"轴 {axis} 不在允许轴 {sorted(self.allowed_axes)} 内（仅 axis2/axis3）。"
            )
        return axis

    def get_position(self, axis: int) -> float:
        axis = self._check_axis(axis)
        return self.positions[axis]

    def move_abs(self, axis: int, pos_mm: float, wait: bool = True):
        axis = self._check_axis(axis)
        pos_mm = float(pos_mm)
        before = self.positions[axis]
        targets = plan_segment_targets(before, pos_mm, self.safe_segment_mm.get(axis))
        if len(targets) > 1:
            print(f"[MockStage] move_abs axis={axis} {before:.4f} -> {pos_mm:.4f} mm "
                  f"分 {len(targets)} 段 (wait={wait})")
        prev = before
        for i, t in enumerate(targets):
            self.positions[axis] = t
            if len(targets) > 1:
                print(f"[MockStage]   段 {i + 1}/{len(targets)}: {prev:.4f} -> {t:.4f} mm")
            prev = t
        if len(targets) == 1:
            print(f"[MockStage] move_abs axis={axis} {before:.4f} -> {pos_mm:.4f} mm (wait={wait})")

    def move_rel(self, axis: int, delta_mm: float, wait: bool = True):
        axis = self._check_axis(axis)
        delta_mm = float(delta_mm)
        before = self.positions[axis]
        self.positions[axis] = before + delta_mm
        print(
            f"[MockStage] move_rel axis={axis} {before:.4f} {'+' if delta_mm >= 0 else '-'}"
            f"{abs(delta_mm):.4f} -> {self.positions[axis]:.4f} mm (wait={wait})"
        )

    def stop_all(self):
        print("[MockStage] stop_all（模拟，所有轴停止）")

    # ------------------------------------------------------------------ #
    def __enter__(self):
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
