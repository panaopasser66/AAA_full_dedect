"""检测结果输出：candidates.csv、review.png 总览图、单候选 crop 局部图。"""
from __future__ import annotations

import csv
from pathlib import Path

import numpy as np

import matplotlib
matplotlib.use("Agg")  # 无显示环境
import matplotlib.pyplot as plt  # noqa: E402

CSV_FIELDS = ["rank", "x0", "y", "d10", "d05", "d15", "polarity", "score"]


def save_candidates_csv(candidates, path) -> None:
    """把候选写入 CSV（每行一个候选，含 6 点也可选）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for c in candidates:
            writer.writerow({k: c[k] for k in CSV_FIELDS})


def _clim(arr, sigma=3.0):
    s = float(np.std(arr)) or 1.0
    return -sigma * s, sigma * s


def _mark(ax, x, y, color, label):
    ax.plot(x, y, marker="o", markersize=7, markerfacecolor="none",
            markeredgecolor=color, markeredgewidth=1.5)
    ax.annotate(label, (x, y), color=color, fontsize=7,
                xytext=(3, 3), textcoords="offset points")


def save_review_png(img0, img10, img15, D10, D05, D15, candidates,
                    out_path, max_show=20) -> None:
    """总览 review 图：每个候选一行，显示 D10/D05/D15 的局部并标注 6 点。"""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    shown = candidates[:max_show]
    n = len(shown)
    if n == 0:
        # 没有候选也产出一张占位图，便于流程不中断。
        fig, ax = plt.subplots(figsize=(6, 2))
        ax.text(0.5, 0.5, "no candidates", ha="center", va="center")
        ax.axis("off")
        fig.savefig(str(out_path), dpi=120, bbox_inches="tight")
        plt.close(fig)
        return

    half = 40
    diffs = [("D10", D10), ("D05", D05), ("D15", D15)]
    fig, axes = plt.subplots(n, 3, figsize=(9, 3 * n))
    if n == 1:
        axes = axes.reshape(1, 3)

    for r, c in enumerate(shown):
        x0, y = c["x0"], c["y"]
        for col, (name, D) in enumerate(diffs):
            ax = axes[r, col]
            vmin, vmax = _clim(D)
            ax.imshow(D, cmap="gray", vmin=vmin, vmax=vmax)
            cx = x0 + (c["d15"] / 2.0)
            ax.set_xlim(cx - half, cx + half)
            ax.set_ylim(y + half, y - half)
            pts = c["points"]
            if name == "D10":
                _mark(ax, *pts["D10_left"], "red", "x0")
                _mark(ax, *pts["D10_right"], "lime", "+d10")
            elif name == "D05":
                _mark(ax, *pts["D05_left"], "red", "+d10")
                _mark(ax, *pts["D05_right"], "lime", "+d15")
            else:
                _mark(ax, *pts["D15_left"], "red", "x0")
                _mark(ax, *pts["D15_right"], "lime", "+d15")
            if col == 0:
                ax.set_ylabel(
                    f"#{c['rank']} x0={x0:.0f} y={y:.0f}\n"
                    f"d10={c['d10']:.0f} d05={c['d05']:.0f}\n"
                    f"score={c['score']:.2f} {c['polarity']}",
                    fontsize=7,
                )
            ax.set_title(name, fontsize=8)
            ax.set_xticks([])
            ax.set_yticks([])

    fig.suptitle(f"three-position defect review (top {n})", fontsize=10)
    fig.tight_layout(rect=(0, 0, 1, 0.99))
    fig.savefig(str(out_path), dpi=120)
    plt.close(fig)


def save_candidate_crops(img0, img10, img15, D10, D05, D15, candidates,
                         out_dir, crop_size=80) -> None:
    """为每个候选保存一张局部图（原图三张 + 差分三张）。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    half = int(crop_size // 2)

    panels = [
        ("AVG0.00", img0, "img"), ("AVG0.10", img10, "img"), ("AVG0.15", img15, "img"),
        ("D10", D10, "diff"), ("D05", D05, "diff"), ("D15", D15, "diff"),
    ]

    for c in candidates:
        x0, y = c["x0"], c["y"]
        cx = int(round(x0 + c["d15"] / 2.0))
        cy = int(round(y))
        fig, axes = plt.subplots(2, 3, figsize=(9, 6))
        axes = axes.ravel()
        for ax, (name, A, kind) in zip(axes, panels):
            A = np.asarray(A)
            if kind == "diff":
                vmin, vmax = _clim(A)
                ax.imshow(A, cmap="gray", vmin=vmin, vmax=vmax)
            else:
                ax.imshow(A, cmap="gray")
            ax.set_xlim(cx - half, cx + half)
            ax.set_ylim(cy + half, cy - half)
            ax.set_title(name, fontsize=8)
            ax.set_xticks([])
            ax.set_yticks([])
            pts = c["points"]
            if name == "D10":
                _mark(ax, *pts["D10_left"], "red", "x0")
                _mark(ax, *pts["D10_right"], "lime", "+d10")
            elif name == "D05":
                _mark(ax, *pts["D05_left"], "red", "+d10")
                _mark(ax, *pts["D05_right"], "lime", "+d15")
            elif name == "D15":
                _mark(ax, *pts["D15_left"], "red", "x0")
                _mark(ax, *pts["D15_right"], "lime", "+d15")
        fig.suptitle(
            f"#{c['rank']} x0={x0:.0f} y={y:.0f} d10={c['d10']:.0f} "
            f"d05={c['d05']:.0f} score={c['score']:.2f} {c['polarity']}",
            fontsize=9,
        )
        fig.tight_layout(rect=(0, 0, 1, 0.97))
        fig.savefig(str(out_dir / f"cand_{c['rank']:03d}.png"), dpi=110)
        plt.close(fig)
