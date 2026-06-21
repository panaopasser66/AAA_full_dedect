"""扫描执行器（当前仅 dry-run）。

本阶段只编排「平台移动 + 占位的拍图/检测打印」，不接相机、不控 X-ray、
不做真实图像处理。所有移动一律使用绝对坐标，杜绝相对位移累加漂移。

命令行入口::

    python -m wafer_scanner.scan.scan_runner \
        --config config/default.yaml --region 0 20 0 15

需保证 ``src`` 在 PYTHONPATH 上（例如在仓库根目录设置 PYTHONPATH=src）。
"""
from __future__ import annotations

import sys
import argparse
from pathlib import Path
from typing import List, Dict

import yaml

# 允许直接 ``python src/wafer_scanner/scan/scan_runner.py`` 运行：把 src 加入路径。
_SRC_ROOT = Path(__file__).resolve().parents[2]
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from wafer_scanner.scan.scan_planner import make_grid  # noqa: E402
from wafer_scanner.hardware.mock_stage import MockStage  # noqa: E402


def load_config(path: str | Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_stage(config: dict):
    """根据 config 选择平台：模拟（MockStage）或真实适配器（SMC600StageAdapter）。"""
    use_mock = bool(config.get("runtime", {}).get("use_mock_stage", True))
    if use_mock:
        return MockStage(config)
    # 真实适配器（其内部仍受 runtime.dry_run 控制，dry_run=True 时只打印不发指令）。
    from wafer_scanner.hardware.stage_adapter import SMC600StageAdapter
    return SMC600StageAdapter(config)


def run_dry_scan(config: dict, region: List[float]) -> List[Dict]:
    """对给定矩形区域执行一次 dry-run 扫描，返回 view 列表。"""
    stage_cfg = config.get("stage", {})
    axis_x = int(stage_cfg.get("axis_x", 2))
    axis_y = int(stage_cfg.get("axis_y", 3))
    pair_shift_mm = float(stage_cfg.get("pair_shift_mm", 0.1))
    step_x = float(stage_cfg.get("step_x_mm", 10.0))
    step_y = float(stage_cfg.get("step_y_mm", 7.5))

    x_min, x_max, y_min, y_max = region
    views = make_grid(x_min, x_max, y_min, y_max, step_x, step_y)

    print("=" * 60)
    print(f"[scan] 区域 X[{x_min}, {x_max}] Y[{y_min}, {y_max}] "
          f"步距 X={step_x} Y={step_y} -> {len(views)} 个 view")
    print(f"[scan] axis_x={axis_x} axis_y={axis_y} pair_shift={pair_shift_mm} mm")
    print("=" * 60)

    stage = build_stage(config)
    stage.open()
    try:
        for view in views:
            vid, x, y = view["view_id"], view["x"], view["y"]
            print(f"\n--- view {vid}: base=({x}, {y}) mm ---")

            # 1) 移动到 base 坐标（全程绝对坐标）
            stage.move_abs(axis_x, x)
            stage.move_abs(axis_y, y)
            print("capture A")

            # 2) X 方向微移 pair_shift_mm，仍用绝对坐标（x + shift），不做相对累加
            stage.move_abs(axis_x, x + pair_shift_mm)
            print("capture B")

            # 3) 占位：A/B 相减 + 黑白点对检测（本阶段不实现）
            print("subtract and detect")
    finally:
        stage.stop_all()
        stage.close()

    print(f"\n[scan] dry-run 完成，共处理 {len(views)} 个 view")
    return views


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="碳化硅半片晶圆 dry-run 扫描（不接相机/X-ray）。",
    )
    parser.add_argument(
        "--config", default="config/default.yaml",
        help="YAML 配置文件路径（默认 config/default.yaml）",
    )
    parser.add_argument(
        "--region", nargs=4, type=float, metavar=("X_MIN", "X_MAX", "Y_MIN", "Y_MAX"),
        default=[0.0, 20.0, 0.0, 15.0],
        help="teach 的矩形区域：x_min x_max y_min y_max（mm）",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    config = load_config(args.config)
    run_dry_scan(config, args.region)


if __name__ == "__main__":
    main()
