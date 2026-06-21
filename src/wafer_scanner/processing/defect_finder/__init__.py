"""三位置差分 defect 检测子模块（离线）。

针对同一区域、水平移动后的三张平均图（AVG0.00 / AVG0.10 / AVG0.15），
构造差分图 D10/D05/D15，并用链式黑白点对规律检出真实 defect。

不接真实轴 / 相机 / X-ray，纯离线图像分析。
"""

from .diff_builder import load_image, save_diff_image, build_three_diffs
from .pair_detector import robust_zscore, score_pair_at
from .chain_detector import detect_three_position_chains

__all__ = [
    "load_image",
    "save_diff_image",
    "build_three_diffs",
    "robust_zscore",
    "score_pair_at",
    "detect_three_position_chains",
]
