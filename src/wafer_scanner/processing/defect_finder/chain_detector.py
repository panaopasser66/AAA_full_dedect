"""链式三位置 defect 检测核心。

真 defect 随水平移动向右平移，在三张差分图中形成链式黑白点对：

    D10: x0,        x0+d10        （距离 d10 ≈ 16 px）
    D05: x0+d10,    x0+d10+d05    （距离 d05 ≈ 8  px）
    D15: x0,        x0+d10+d05    （距离 d15 = d10+d05 ≈ 24 px）

每条链共 6 个点。黑白顺序（极性）可能因差分方向相反，故两种极性都打分。
评分采用 weakest-link：六点强度的最小值为主，辅以均值，避免链条不完整的假阳性。

实现为全图向量化：对每个 (d10, d05) 组合，用数组平移一次性算出所有 (x0, y) 的分数。
"""
from __future__ import annotations

import numpy as np
from scipy.ndimage import maximum_filter1d

from .pair_detector import robust_zscore, POL_NEG_POS, POL_POS_NEG

_NEG_INF = np.float32(-1e30)
_MEAN_WEIGHT = 0.25  # 均值在总分中的权重（主项是 weakest-link 的最小值）


def _shift_left(arr, s, fill):
    """把数组沿 x 轴左移 s 列：out[:, x] = arr[:, x+s]；越界处填 fill。"""
    out = np.full_like(arr, fill)
    if s == 0:
        out[:] = arr
    elif s < arr.shape[1]:
        out[:, : arr.shape[1] - s] = arr[:, s:]
    return out


def detect_three_position_chains(
    D10,
    D05,
    D15,
    valid_mask,
    expected_d10=16,
    expected_d05=8,
    d10_tolerance=4,
    d05_tolerance=3,
    y_tolerance=3,
    threshold_score=2.0,
    edge_margin=30,
    max_candidates=100,
    smooth_sigma=0.8,
    bg_sigma=20.0,
):
    """检出三位置链式 defect。

    Returns
    -------
    list[dict]
        每个候选含 rank/x0/y/d10/d05/d15/polarity/score/points。
    """
    valid_mask = np.asarray(valid_mask, dtype=bool)
    H, W = valid_mask.shape
    yt = int(y_tolerance)

    # 1) 三张差分图 -> 稳健 z-score
    Z10 = robust_zscore(D10, valid_mask, smooth_sigma, bg_sigma)
    Z05 = robust_zscore(D05, valid_mask, smooth_sigma, bg_sigma)
    Z15 = robust_zscore(D15, valid_mask, smooth_sigma, bg_sigma)

    # 累积每个像素的最佳分数及对应参数
    best_score = np.full((H, W), _NEG_INF, dtype=np.float32)
    best_d10 = np.zeros((H, W), dtype=np.int16)
    best_d05 = np.zeros((H, W), dtype=np.int16)
    best_pol = np.zeros((H, W), dtype=np.int8)  # 0=neg-pos, 1=pos-neg

    d10_lo, d10_hi = expected_d10 - d10_tolerance, expected_d10 + d10_tolerance
    d05_lo, d05_hi = expected_d05 - d05_tolerance, expected_d05 + d05_tolerance

    for d10 in range(max(1, d10_lo), d10_hi + 1):
        for d05 in range(max(1, d05_lo), d05_hi + 1):
            d15 = d10 + d05
            if d15 >= W:
                continue

            # 六点「带符号 z」按极性 A(neg-pos) 的取向对齐到 x0（同一行 y）：
            #   D10 左@x0(neg) 右@x0+d10(pos)
            #   D05 左@x0+d10(neg) 右@x0+d15(pos)
            #   D15 左@x0(neg) 右@x0+d15(pos)
            # 强度 = 期望正取 +z、期望负取 -z；越大越符合极性 A。
            a1 = -Z10                              # D10 左, 期望负
            a2 = _shift_left(Z10, d10, 0.0)        # D10 右, 期望正
            a3 = -_shift_left(Z05, d10, 0.0)       # D05 左, 期望负
            a4 = _shift_left(Z05, d15, 0.0)        # D05 右, 期望正
            a5 = -Z15                              # D15 左, 期望负
            a6 = _shift_left(Z15, d15, 0.0)        # D15 右, 期望正
            stackA = np.stack([a1, a2, a3, a4, a5, a6], axis=0)

            minA = stackA.min(axis=0)
            maxA = stackA.max(axis=0)
            meanA = stackA.mean(axis=0)

            # 同一行上的链评分（weakest-link 主项 + 均值补充）。
            # 极性 B(pos-neg) 即把所有期望符号取反：strength_B = -strength_A，
            # 故 minB = -maxA、meanB = -meanA。
            scoreA = minA + _MEAN_WEIGHT * meanA
            scoreB = (-maxA) + _MEAN_WEIGHT * (-meanA)

            # 有效性：x0、x0+d10、x0+d15 三处都需在 valid_mask 内
            vshift_d10 = _shift_left(valid_mask, d10, False)
            vshift_d15 = _shift_left(valid_mask, d15, False)
            combined = valid_mask & vshift_d10 & vshift_d15

            # 边缘约束：x0 >= edge_margin 且 x0+d15 <= W-1-edge_margin；y 同理
            combined[:edge_margin, :] = False
            combined[H - edge_margin:, :] = False
            combined[:, :edge_margin] = False
            col_max = W - edge_margin - d15
            if col_max < W:
                combined[:, max(col_max, 0):] = False

            # y_tolerance：允许整条链在竖直方向小幅平移。
            # 对「整条链同一行」的分数做竖直 max 滤波（链条保持相干，不会各点各取一行）。
            invalid = ~combined
            for pol_idx, score_map in ((0, scoreA), (1, scoreB)):
                sm = np.where(combined, score_map, _NEG_INF).astype(np.float32)
                if yt > 0:
                    sm = maximum_filter1d(sm, size=2 * yt + 1, axis=0, mode="nearest")
                # 候选中心像素本身仍须有效。
                sm[invalid] = _NEG_INF
                cand = sm > best_score
                if cand.any():
                    best_score[cand] = sm[cand]
                    best_d10[cand] = d10
                    best_d05[cand] = d05
                    best_pol[cand] = pol_idx

    # 3) 阈值筛选 + 收集候选
    ys, xs = np.where(best_score > threshold_score)
    if ys.size == 0:
        return []
    scores = best_score[ys, xs]
    order = np.argsort(scores)[::-1]
    ys, xs, scores = ys[order], xs[order], scores[order]

    # 4) 非极大值抑制（同一 defect 只保留最强）
    # y 方向抑制半径取 2*y_tolerance：竖直 max 滤波会把同一条链铺展到 ±y_tolerance 行，
    # 用更大的半径把它们合并成一个。
    nms_x = max(d05_tolerance, expected_d05 // 2)
    nms_y = max(1, 2 * y_tolerance)
    accepted = []
    acc_yx = []
    for y, x, s in zip(ys, xs, scores):
        dup = False
        for (ay, ax) in acc_yx:
            if abs(int(x) - ax) <= nms_x and abs(int(y) - ay) <= nms_y:
                dup = True
                break
        if dup:
            continue
        acc_yx.append((int(y), int(x)))
        d10 = int(best_d10[y, x])
        d05 = int(best_d05[y, x])
        d15 = d10 + d05
        pol = POL_NEG_POS if best_pol[y, x] == 0 else POL_POS_NEG
        x0 = float(x)
        yy = float(y)
        accepted.append({
            "x0": x0,
            "y": yy,
            "d10": float(d10),
            "d05": float(d05),
            "d15": float(d15),
            "polarity": pol,
            "score": float(s),
            "points": {
                "D10_left": [x0, yy],
                "D10_right": [x0 + d10, yy],
                "D05_left": [x0 + d10, yy],
                "D05_right": [x0 + d15, yy],
                "D15_left": [x0, yy],
                "D15_right": [x0 + d15, yy],
            },
        })
        if len(accepted) >= max_candidates:
            break

    for rank, c in enumerate(accepted):
        c["rank"] = rank
    # 把 rank 放到字典最前（重建顺序，便于阅读）
    accepted = [{"rank": c.pop("rank"), **c} for c in accepted]
    return accepted
