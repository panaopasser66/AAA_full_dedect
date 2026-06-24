"""真实运动平台适配器：把扫描软件需要的统一接口转接到已有的 SMC600Controller。

设计原则
--------
* 不直接调用 LTSMC.dll，只调用 SMC600Controller 的高层 API。
* 不重写、不大改底层控制层。
* 扫描默认只允许使用 axis2（X）和 axis3（Y），由 config 的 allowed_axes 控制。
* 每次移动前做「单次最大位移」检查，阈值来自 config（stage.max_single_move_mm），
  不写死在代码里。
* 支持 dry_run=True（透传给 SMC600Controller，由它打印而不真正发指令）。

注意：SMC600Controller 自身还有一层独立的 MAX_SINGLE_MOVE 安全限制（见 axis_control
模块）。本适配器的检查是「扫描业务层」额外的一道闸，二者不冲突、互不替代。
"""
from __future__ import annotations

import sys
from pathlib import Path

# 让 ``import axis_control.smc600_controller`` 在任意工作目录下都能解析：
# 本文件位于 <repo>/src/wafer_scanner/hardware/stage_adapter.py，
# axis_control 位于 <repo>/axis_control，故 repo 根目录是上溯 4 层。
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from axis_control.smc600_controller import SMC600Controller  # noqa: E402
from wafer_scanner.hardware.segmented_move import plan_segment_targets  # noqa: E402


class StageError(RuntimeError):
    """适配器层的错误（轴不允许、超出单次最大位移等）。"""


class SMC600StageAdapter:
    """扫描软件使用的真实平台接口，内部委托给 SMC600Controller。

    config 期望形如::

        {
          "runtime": {"dry_run": bool},
          "stage": {
              "allowed_axes": [2, 3],
              "max_single_move_mm": {"2": 12.0, "3": 9.0},
          },
          "smc600": {"card_no": 0, "link": "ethernet",
                     "address": "192.168.5.11", "baudrate": 115200},
        }
    """

    def __init__(self, config: dict):
        self.config = config or {}
        stage_cfg = self.config.get("stage", {})
        smc_cfg = self.config.get("smc600", {})
        runtime_cfg = self.config.get("runtime", {})

        self.dry_run = bool(runtime_cfg.get("dry_run", True))

        # 允许的扫描轴（默认仅 X=2、Y=3）。
        self.allowed_axes = set(int(a) for a in stage_cfg.get("allowed_axes", [2, 3]))

        # 单次最大位移（mm），从 config 读取，键可能是字符串或整数。
        raw_limits = stage_cfg.get("max_single_move_mm", {}) or {}
        self.max_single_move_mm = {int(k): float(v) for k, v in raw_limits.items()}

        # 长距离移动的分段步长（mm）。大移动会被切成不超过该值的若干小段，
        # 以满足底层 SMC600Controller 的 MAX_SINGLE_MOVE 限制（5.0mm）。
        raw_seg = stage_cfg.get("safe_segment_mm", {}) or {}
        self.safe_segment_mm = {int(k): float(v) for k, v in raw_seg.items()}

        # 底层控制器（真实或 dry_run），此处只构造，open() 时才连接。
        self.controller = SMC600Controller(
            card_no=int(smc_cfg.get("card_no", 0)),
            link=str(smc_cfg.get("link", "ethernet")),
            address=str(smc_cfg.get("address", "192.168.5.11")),
            baudrate=int(smc_cfg.get("baudrate", 115200)),
            dry_run=self.dry_run,
        )
        self._opened = False

    # ------------------------------------------------------------------ #
    # 连接管理
    # ------------------------------------------------------------------ #
    def open(self):
        """连接控制卡并配置扫描所用轴。"""
        if self._opened:
            return
        self.controller.open()
        # 只配置允许扫描的轴，避免对无关轴下发任何配置指令。
        for axis in sorted(self.allowed_axes):
            self.controller.configure_axis(axis)
        self._opened = True
        print(f"[StageAdapter] open 完成，dry_run={self.dry_run}, 允许轴={sorted(self.allowed_axes)}")

    def close(self):
        if not self._opened:
            return
        try:
            self.controller.close()
        finally:
            self._opened = False
        print("[StageAdapter] close 完成")

    # ------------------------------------------------------------------ #
    # 安全检查
    # ------------------------------------------------------------------ #
    def _check_axis(self, axis: int):
        axis = int(axis)
        if axis not in self.allowed_axes:
            raise StageError(
                f"轴 {axis} 不在允许扫描的轴范围 {sorted(self.allowed_axes)} 内。"
                "扫描只允许 axis2(X) 和 axis3(Y)。"
            )
        return axis

    def _check_single_move(self, axis: int, delta_mm: float):
        """单次位移上限检查。阈值来自 config；未配置则不限制（交由底层兜底）。"""
        limit = self.max_single_move_mm.get(int(axis))
        if limit is None:
            return
        if abs(delta_mm) > limit:
            raise StageError(
                f"axis={axis} 单次位移 {delta_mm:g} mm 超过配置上限 "
                f"{limit:g} mm（stage.max_single_move_mm）。"
            )

    # ------------------------------------------------------------------ #
    # 统一接口
    # ------------------------------------------------------------------ #
    def get_position(self, axis: int) -> float:
        axis = self._check_axis(axis)
        return float(self.controller.get_position(axis))

    def move_abs(self, axis: int, pos_mm: float, wait: bool = True):
        axis = self._check_axis(axis)
        pos_mm = float(pos_mm)
        current = self.get_position(axis)
        # 把大移动切成不超过 safe_segment_mm 的若干段，逐段下发绝对坐标。
        targets = plan_segment_targets(current, pos_mm, self.safe_segment_mm.get(axis))
        if len(targets) > 1:
            print(f"[StageAdapter] move_abs axis={axis} {current:.4f} -> {pos_mm:.4f} mm "
                  f"分 {len(targets)} 段（每段<= {self.safe_segment_mm.get(axis):g} mm）")
        prev = current
        for i, t in enumerate(targets):
            # 业务层单次位移校验按每一段计算（分段后每段都应远小于上限）。
            self._check_single_move(axis, t - prev)
            self.controller.move_absolute(axis, t, wait=wait)
            prev = t

    def move_rel(self, axis: int, delta_mm: float, wait: bool = True):
        axis = self._check_axis(axis)
        delta_mm = float(delta_mm)
        self._check_single_move(axis, delta_mm)
        self.controller.move_relative(axis, delta_mm, wait=wait)

    def stop_all(self):
        self.controller.stop_all()

    # ------------------------------------------------------------------ #
    # 上下文管理
    # ------------------------------------------------------------------ #
    def __enter__(self):
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if self._opened:
                self.stop_all()
        finally:
            self.close()
