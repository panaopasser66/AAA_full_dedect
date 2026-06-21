"""差分图的基础打分工具：robust z-score 与单点对评分。

robust z-score 流程：
  1. 轻微 Gaussian smooth 去像素噪声；
  2. 减去大尺度 Gaussian background 去缓变本底；
  3. 用 median + MAD 估计噪声水平，得到稳健 z-score；
  4. invalid 区域置 0（后续 detector 不在 invalid 区域检测）。
"""
from __future__ import annotations

import numpy as np
from scipy.ndimage import gaussian_filter

# 极性定义
POL_NEG_POS = "neg-pos"  # 左负右正
POL_POS_NEG = "pos-neg"  # 左正右负

_MAD_TO_SIGMA = 1.4826  # 正态分布下 MAD 到标准差的换算系数


def robust_zscore(D, valid_mask=None, smooth_sigma: float = 0.8,
                  bg_sigma: float = 20.0) -> np.ndarray:
    """把差分图转成稳健 z-score 图。

    Parameters
    ----------
    D : ndarray
        差分图（float）。
    valid_mask : ndarray of bool, optional
        有效区掩膜；无效区在统计噪声时被排除，并在输出中置 0。
    smooth_sigma : float
        去噪的小尺度高斯 sigma。
    bg_sigma : float
        估计本底的大尺度高斯 sigma。

    Returns
    -------
    Z : ndarray of float32
        稳健 z-score 图，invalid 区域为 0。
    """
    D = np.asarray(D, dtype=np.float32)
    if valid_mask is None:
        valid_mask = np.ones(D.shape, dtype=bool)
    else:
        valid_mask = np.asarray(valid_mask, dtype=bool)

    # 用有效区中位数填充无效区，避免无效区干扰高斯滤波边界。
    fill = float(np.median(D[valid_mask])) if valid_mask.any() else 0.0
    Dfilled = np.where(valid_mask, D, fill).astype(np.float32)

    smoothed = gaussian_filter(Dfilled, sigma=smooth_sigma)
    background = gaussian_filter(Dfilled, sigma=bg_sigma)
    detr = smoothed - background

    vals = detr[valid_mask]
    if vals.size == 0:
        return np.zeros_like(D, dtype=np.float32)
    med = float(np.median(vals))
    mad = float(np.median(np.abs(vals - med)))
    sigma = _MAD_TO_SIGMA * mad
    if sigma <= 1e-12:
        sigma = float(np.std(vals)) or 1.0

    Z = (detr - med) / sigma
    Z = Z.astype(np.float32)
    Z[~valid_mask] = 0.0
    return Z


def _point_strength(Z, y, x, want_positive: bool) -> float:
    """单点按期望极性的「强度」：期望正时取 +Z，期望负时取 -Z。

    越大表示越符合期望极性。越界返回 -inf。
    """
    h, w = Z.shape
    if not (0 <= y < h and 0 <= x < w):
        return float("-inf")
    v = float(Z[y, x])
    return v if want_positive else -v


def score_pair_at(Z, y, x_left, x_right, polarity) -> float:
    """对 (y, x_left)–(y, x_right) 这一对点按指定极性打分。

    polarity:
        "neg-pos"：左点期望负、右点期望正；
        "pos-neg"：左点期望正、右点期望负。

    返回该 pair 的强度分数（weakest-link：取两点强度的较小者）。
    """
    if polarity == POL_NEG_POS:
        left_pos, right_pos = False, True
    elif polarity == POL_POS_NEG:
        left_pos, right_pos = True, False
    else:
        raise ValueError(f"未知极性 {polarity!r}，应为 {POL_NEG_POS!r} 或 {POL_POS_NEG!r}")

    s_left = _point_strength(Z, int(round(y)), int(round(x_left)), left_pos)
    s_right = _point_strength(Z, int(round(y)), int(round(x_right)), right_pos)
    return min(s_left, s_right)
