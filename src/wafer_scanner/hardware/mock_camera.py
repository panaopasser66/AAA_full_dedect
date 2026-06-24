"""内存模拟相机：用于代码机开发 / dry-run，不连接 Micro-Manager。

接口与 MicroManagerCamera 完全一致（open/close/capture_average），但只在内存里
合成一张确定性的平均图返回，绝不 import pycromanager、绝不建立 Core 连接。

合成图特性：
* 形状 = (image.height, image.width)，dtype=uint16；
* 一个温和的水平梯度叠加一个常数底，整体远低于 saturation_threshold，
  这样默认不会触发「晶圆外过曝跳过」逻辑；
* ``saturate=True`` 时返回一张几乎全饱和的图，便于测试跳过分支。
"""
from __future__ import annotations

from typing import Optional

import numpy as np


class MockCamera:
    """与 MicroManagerCamera 接口对齐的纯内存模拟相机。"""

    def __init__(self, config: dict | None = None):
        self.config = config or {}
        cam_cfg = self.config.get("camera", {})
        img_cfg = self.config.get("image", {})
        self.exposure_ms = float(cam_cfg.get("exposure_ms", 150))
        self.frames = int(cam_cfg.get("frames", 500))
        self.width = int(img_cfg.get("width", 2048))
        self.height = int(img_cfg.get("height", 1544))
        self.saturation_threshold = float(img_cfg.get("saturation_threshold", 4000))
        self._opened = False

    # ------------------------------------------------------------------ #
    def open(self):
        self._opened = True
        print(f"[MockCamera] open（模拟），{self.width}x{self.height} "
              f"exposure={self.exposure_ms}ms frames={self.frames}")

    def close(self):
        self._opened = False
        print("[MockCamera] close（模拟）")

    # ------------------------------------------------------------------ #
    def capture_average(
        self,
        exposure_ms: Optional[float] = None,
        frames: Optional[int] = None,
        saturate: bool = False,
    ) -> np.ndarray:
        """返回一张确定性的 uint16 平均图（不真正拍照、不 sleep）。

        ``saturate=True`` 时返回几乎全饱和图，用于测试过曝跳过分支。
        """
        if not self._opened:
            raise RuntimeError("MockCamera 未 open。")
        frames = self.frames if frames is None else int(frames)

        if saturate:
            avg = np.full((self.height, self.width),
                          self.saturation_threshold + 100.0, dtype=np.float32)
        else:
            # 水平梯度（约 800..1200）+ 常数底，整体远低于过曝阈值。
            grad = np.linspace(800.0, 1200.0, self.width, dtype=np.float32)
            avg = np.broadcast_to(grad, (self.height, self.width)).astype(np.float32)

        avg_u16 = np.clip(np.rint(avg), 0, 65535).astype(np.uint16)
        print(f"[MockCamera] capture_average frames={frames} -> "
              f"shape={avg_u16.shape} dtype={avg_u16.dtype} "
              f"min={int(avg_u16.min())} max={int(avg_u16.max())} mean={float(avg_u16.mean()):.1f}")
        return avg_u16

    # ------------------------------------------------------------------ #
    def __enter__(self):
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
