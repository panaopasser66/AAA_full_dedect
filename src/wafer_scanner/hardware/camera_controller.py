"""相机控制：Micro-Manager 真实相机的多帧平均拍照。

核心约定（来自实验决策）：
* 每个平均图 = ``frames`` 次 snap 的逐像素平均（默认 150ms × 500 帧）。
* **不保存单帧 raw**，只在内存里累加，最后保存一张平均图。
* 平均结果以 ``uint16`` 保存（四舍五入并 clip 到 0..65535）。
* 单帧 snap 失败要重试，默认 retry_count=3。
* 接近探测器满量程（约 4095）时打印 warning。

MockCamera 见 ``mock_camera.py``，接口与本类一致，供 dry-run / 代码机使用。
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Dict, Optional

import numpy as np

# 探测器满量程参考值（12-bit），仅用于 max 接近满量程时的 warning。
FULL_SCALE_REF = 4095


def compute_image_stats(arr: np.ndarray, saturation_threshold: float) -> Dict[str, float]:
    """计算一张平均图的统计量：min/max/mean 与饱和像素占比。"""
    a = np.asarray(arr, dtype=np.float32)
    total = a.size if a.size else 1
    sat_ratio = float(np.count_nonzero(a >= float(saturation_threshold))) / total
    return {
        "min": float(a.min()) if a.size else 0.0,
        "max": float(a.max()) if a.size else 0.0,
        "mean": float(a.mean()) if a.size else 0.0,
        "sat_ratio": sat_ratio,
    }


def save_average_tif(path, arr) -> str:
    """把平均图保存为 uint16 tif。无 tifffile 时回退 .npy。返回实际保存路径。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(arr)
    if arr.dtype != np.uint16:
        arr = np.clip(np.rint(arr.astype(np.float32)), 0, 65535).astype(np.uint16)
    try:
        import tifffile
        tifffile.imwrite(str(path), arr)
        return str(path)
    except Exception:  # pragma: no cover - 仅在无 tifffile 环境触发
        npy_path = path.with_suffix(".npy")
        np.save(str(npy_path), arr)
        return str(npy_path)


class MicroManagerCamera:
    """通过 pycromanager / MMCore 的默认 ``Core()`` 连接驱动相机做多帧平均。

    本类只在真实硬件模式（use_mock_camera=false）下使用。代码机上不应实例化，
    因为它会尝试 ``import pycromanager`` 并建立默认 Core 连接。
    """

    def __init__(self, config: dict):
        self.config = config or {}
        cam_cfg = self.config.get("camera", {})
        img_cfg = self.config.get("image", {})
        self.exposure_ms = float(cam_cfg.get("exposure_ms", 150))
        self.frames = int(cam_cfg.get("frames", 500))
        self.retry_count = int(cam_cfg.get("retry_count", 3))
        self.retry_sleep_s = float(cam_cfg.get("retry_sleep_s", 0.5))
        self.saturation_threshold = float(img_cfg.get("saturation_threshold", 4000))
        self.core = None
        self._opened = False

    # ------------------------------------------------------------------ #
    def open(self):
        if self._opened:
            return
        # 延迟导入，避免代码机上没有 pycromanager 也能 import 本模块。
        from pycromanager import Core  # type: ignore
        self.core = Core()
        self._opened = True
        print(f"[MMCamera] open 完成（默认 Core），exposure={self.exposure_ms}ms frames={self.frames}")

    def close(self):
        # 默认 Core 连接由 Micro-Manager 进程托管，这里不强制断开，只标记状态。
        self._opened = False
        print("[MMCamera] close 完成")

    # ------------------------------------------------------------------ #
    def _snap_once(self) -> np.ndarray:
        """单帧 snap，带 retry。返回 float32 的 2D 图。"""
        last_err: Optional[Exception] = None
        for attempt in range(1, self.retry_count + 1):
            try:
                self.core.snap_image()
                tagged = self.core.get_tagged_image()
                h = int(tagged.tags["Height"])
                w = int(tagged.tags["Width"])
                return np.reshape(tagged.pix, (h, w)).astype(np.float32)
            except Exception as exc:  # pragma: no cover - 真实硬件路径
                last_err = exc
                print(f"[MMCamera] snap 第 {attempt}/{self.retry_count} 次失败: {exc}")
                time.sleep(self.retry_sleep_s)
        raise RuntimeError(f"snap_image 连续 {self.retry_count} 次失败") from last_err

    def capture_average(
        self,
        exposure_ms: Optional[float] = None,
        frames: Optional[int] = None,
    ) -> np.ndarray:
        """拍 ``frames`` 帧并逐像素平均，返回 uint16 平均图（不保存单帧）。"""
        if not self._opened:
            raise RuntimeError("MicroManagerCamera 未 open。")
        exposure_ms = self.exposure_ms if exposure_ms is None else float(exposure_ms)
        frames = self.frames if frames is None else int(frames)

        self.core.set_exposure(exposure_ms)
        acc = None
        for _ in range(frames):
            img = self._snap_once()
            acc = img if acc is None else acc + img
        avg = acc / frames
        avg_u16 = np.clip(np.rint(avg), 0, 65535).astype(np.uint16)

        mx = int(avg_u16.max()) if avg_u16.size else 0
        if mx >= 0.98 * FULL_SCALE_REF:
            print(f"[MMCamera] warning: 平均图 max={mx} 接近满量程 {FULL_SCALE_REF}，可能过曝。")
        return avg_u16

    # ------------------------------------------------------------------ #
    def __enter__(self):
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
