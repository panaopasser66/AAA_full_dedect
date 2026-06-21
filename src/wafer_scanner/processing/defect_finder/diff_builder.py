"""差分图构造：读图、保存、构造 D10/D05/D15 与 valid_mask。

约定（来自实验）::

    AVG0.00：初始位置
    AVG0.10：水平移动 0.10 mm 后
    AVG0.15：在 0.10 基础上再移动 0.05 mm，总 0.15 mm

    D10 = img10 - img0     # 期望点对距离 ≈ 16 px
    D05 = img15 - img10    # 期望点对距离 ≈ 8  px
    D15 = img15 - img0     # 期望点对距离 ≈ 24 px
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

# tifffile 优先，缺失时回退 PIL。
try:
    import tifffile as _tiff
except Exception:  # pragma: no cover - 仅在无 tifffile 环境触发
    _tiff = None

try:
    from PIL import Image as _PILImage
except Exception:  # pragma: no cover
    _PILImage = None


def load_image(path) -> np.ndarray:
    """读取一张图并转为 float32 的 2D ndarray。

    优先用 tifffile；没有 tifffile 时用 PIL fallback。多通道图取第一通道。
    """
    path = str(path)
    arr = None
    if _tiff is not None:
        try:
            arr = _tiff.imread(path)
        except Exception:
            arr = None
    if arr is None:
        if _PILImage is None:
            raise RuntimeError(
                f"无法读取 {path}：tifffile 与 PIL 都不可用，请至少安装其一。"
            )
        with _PILImage.open(path) as im:
            arr = np.array(im)

    arr = np.asarray(arr)
    if arr.ndim == 3:
        # 多通道 -> 取第一通道（实验数据应为单通道灰度）。
        arr = arr[..., 0]
    return arr.astype(np.float32)


def save_diff_image(path, arr) -> None:
    """保存差分图为 float32 tif（保留负值与小数）。

    若 tifffile 不可用，回退到 numpy .npy（避免 PIL 无法存 float 的问题）。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(arr, dtype=np.float32)
    if _tiff is not None:
        _tiff.imwrite(str(path), arr)
    else:  # pragma: no cover
        np.save(str(path.with_suffix(".npy")), arr)


def save_diff_png(path, arr, clip_sigma: float = 3.0) -> None:
    """额外保存一张 8-bit 可视化 png（按 ±clip_sigma 归一化到 0-255）。"""
    if _PILImage is None:  # pragma: no cover
        return
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(arr, dtype=np.float32)
    std = float(np.std(arr)) or 1.0
    lo, hi = -clip_sigma * std, clip_sigma * std
    norm = np.clip((arr - lo) / (hi - lo), 0.0, 1.0)
    img8 = (norm * 255).astype(np.uint8)
    _PILImage.fromarray(img8).save(str(path))


def build_three_diffs(img0, img10, img15, saturation_threshold: float = 4000):
    """由三张图构造差分图与有效区掩膜。

    Parameters
    ----------
    img0, img10, img15 : ndarray
        三张已对齐的平均图（任意数值类型，内部转 float32）。
    saturation_threshold : float
        过曝阈值；任一图 >= 该值的像素视为无效（晶圆外过曝区）。

    Returns
    -------
    (D10, D05, D15, valid_mask) : tuple of ndarray
        D10/D05/D15 为 float32 差分图；valid_mask 为 bool 数组。
    """
    a0 = np.asarray(img0, dtype=np.float32)
    a10 = np.asarray(img10, dtype=np.float32)
    a15 = np.asarray(img15, dtype=np.float32)

    if not (a0.shape == a10.shape == a15.shape):
        raise ValueError(
            f"三张图尺寸不一致：{a0.shape}, {a10.shape}, {a15.shape}"
        )

    D10 = a10 - a0
    D05 = a15 - a10
    D15 = a15 - a0

    th = float(saturation_threshold)
    valid_mask = (a0 < th) & (a10 < th) & (a15 < th)

    return D10, D05, D15, valid_mask
