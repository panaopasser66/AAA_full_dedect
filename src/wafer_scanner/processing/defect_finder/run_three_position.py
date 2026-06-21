"""三位置 defect 检测命令行入口（离线）。

示例::

    PYTHONPATH=src python -m wafer_scanner.processing.defect_finder.run_three_position \
      --img0 data/samples/three_position/AVG0.00.tif \
      --img10 data/samples/three_position/AVG0.10.tif \
      --img15 data/samples/three_position/AVG0.15.tif \
      --out data/results/three_position_test \
      --config config/default.yaml

输出目录包含：D10.tif D05.tif D15.tif candidates.csv review.png crops/ summary.txt
"""
from __future__ import annotations

import sys
import argparse
from pathlib import Path

import numpy as np

# 允许直接以脚本方式运行：把 src 加入路径。
_SRC_ROOT = Path(__file__).resolve().parents[3]
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from wafer_scanner.processing.defect_finder.diff_builder import (  # noqa: E402
    load_image, save_diff_image, save_diff_png, build_three_diffs,
)
from wafer_scanner.processing.defect_finder.chain_detector import (  # noqa: E402
    detect_three_position_chains,
)
from wafer_scanner.processing.defect_finder.review_writer import (  # noqa: E402
    save_candidates_csv, save_review_png, save_candidate_crops,
)


def _load_config(path):
    if not path:
        return {}
    try:
        import yaml
    except Exception:
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _detector_params(config):
    """从 config 读取检测参数，缺省回退到默认值。"""
    img_cfg = config.get("image", {}) if config else {}
    det = config.get("three_position_detector", {}) if config else {}
    return {
        "saturation_threshold": float(img_cfg.get("saturation_threshold", 4000)),
        "expected_d10": int(det.get("expected_d10_px", 16)),
        "expected_d05": int(det.get("expected_d05_px", 8)),
        "d10_tolerance": int(det.get("d10_tolerance_px", 4)),
        "d05_tolerance": int(det.get("d05_tolerance_px", 3)),
        "y_tolerance": int(det.get("y_tolerance_px", 3)),
        "threshold_score": float(det.get("threshold_score", 2.0)),
        "edge_margin": int(det.get("edge_margin_px", 30)),
        "max_candidates": int(det.get("max_candidates", 100)),
        "smooth_sigma": float(det.get("smooth_sigma", 0.8)),
        "bg_sigma": float(det.get("bg_sigma", 20.0)),
    }


def _stats_line(name, D):
    pcts = np.percentile(D, [1, 50, 99])
    return (f"{name}: min={D.min():.2f} max={D.max():.2f} "
            f"p1={pcts[0]:.2f} p50={pcts[1]:.2f} p99={pcts[2]:.2f}")


def _write_summary(path, args, shape, D10, D05, D15, valid_mask, candidates, params):
    lines = []
    lines.append("=== three-position defect detection summary ===")
    lines.append(f"img0 : {args.img0}")
    lines.append(f"img10: {args.img10}")
    lines.append(f"img15: {args.img15}")
    lines.append(f"image shape (H, W): {shape[0]} x {shape[1]}")
    lines.append("")
    lines.append(_stats_line("D10", D10))
    lines.append(_stats_line("D05", D05))
    lines.append(_stats_line("D15", D15))
    lines.append("")
    ratio = float(valid_mask.mean())
    lines.append(f"valid_mask ratio: {ratio:.4f} "
                 f"(saturation_threshold={params['saturation_threshold']:.0f})")
    lines.append(f"detector params: {params}")
    lines.append("")
    lines.append(f"candidate count: {len(candidates)}")
    lines.append("")
    lines.append("top 10 candidates:")
    header = f"{'rank':>4} {'x0':>7} {'y':>7} {'d10':>5} {'d05':>5} {'d15':>5} {'score':>7} polarity"
    lines.append(header)
    for c in candidates[:10]:
        lines.append(
            f"{c['rank']:>4} {c['x0']:>7.1f} {c['y']:>7.1f} {c['d10']:>5.0f} "
            f"{c['d05']:>5.0f} {c['d15']:>5.0f} {c['score']:>7.3f} {c['polarity']}"
        )
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="三位置链式 defect 离线检测")
    p.add_argument("--img0", required=True, help="AVG0.00 初始位置图")
    p.add_argument("--img10", required=True, help="AVG0.10 移动 0.10mm 图")
    p.add_argument("--img15", required=True, help="AVG0.15 总移动 0.15mm 图")
    p.add_argument("--out", required=True, help="结果输出目录")
    p.add_argument("--config", default="config/default.yaml", help="YAML 配置")
    p.add_argument("--max-show", type=int, default=20, help="review.png 显示的候选数")
    p.add_argument("--crop-size", type=int, default=80, help="crop 局部图边长 px")
    p.add_argument("--no-crops", action="store_true", help="跳过逐候选 crop 输出")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    config = _load_config(args.config)
    params = _detector_params(config)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"[load] {args.img0}")
    img0 = load_image(args.img0)
    print(f"[load] {args.img10}")
    img10 = load_image(args.img10)
    print(f"[load] {args.img15}")
    img15 = load_image(args.img15)

    D10, D05, D15, valid_mask = build_three_diffs(
        img0, img10, img15, saturation_threshold=params["saturation_threshold"]
    )
    print(f"[diff] shape={D10.shape} valid_ratio={valid_mask.mean():.4f}")

    # 保存差分图（float32 tif + 可视化 png）
    save_diff_image(out_dir / "D10.tif", D10)
    save_diff_image(out_dir / "D05.tif", D05)
    save_diff_image(out_dir / "D15.tif", D15)
    save_diff_png(out_dir / "D10.png", D10)
    save_diff_png(out_dir / "D05.png", D05)
    save_diff_png(out_dir / "D15.png", D15)

    print("[detect] 搜索链式点对 ...")
    candidates = detect_three_position_chains(
        D10, D05, D15, valid_mask,
        expected_d10=params["expected_d10"],
        expected_d05=params["expected_d05"],
        d10_tolerance=params["d10_tolerance"],
        d05_tolerance=params["d05_tolerance"],
        y_tolerance=params["y_tolerance"],
        threshold_score=params["threshold_score"],
        edge_margin=params["edge_margin"],
        max_candidates=params["max_candidates"],
        smooth_sigma=params["smooth_sigma"],
        bg_sigma=params["bg_sigma"],
    )
    print(f"[detect] 候选数 = {len(candidates)}")

    save_candidates_csv(candidates, out_dir / "candidates.csv")
    save_review_png(img0, img10, img15, D10, D05, D15, candidates,
                    out_dir / "review.png", max_show=args.max_show)
    if not args.no_crops:
        save_candidate_crops(img0, img10, img15, D10, D05, D15,
                             candidates[:args.max_show], out_dir / "crops",
                             crop_size=args.crop_size)
    _write_summary(out_dir / "summary.txt", args, D10.shape,
                   D10, D05, D15, valid_mask, candidates, params)

    print(f"[done] 结果写入 {out_dir}")
    if candidates:
        print("[top] " + ", ".join(
            f"#{c['rank']}(x0={c['x0']:.0f},y={c['y']:.0f},s={c['score']:.2f})"
            for c in candidates[:5]
        ))


if __name__ == "__main__":
    main()
