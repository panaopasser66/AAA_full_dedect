"""axis2 单行水平自动扫描 runner（第一版）。

固定 axis3（Y）高度，只沿 axis2（X）扫一排：每个 view 在 base x 拍 A，
在 x + pair_shift 拍 B，保存 D=B-A 及 metadata。**不移动 axis3、不控 X-ray、
不保存单帧 raw、不做完整 1/4 圆扫描。**

命令行示例::

    PYTHONPATH=src python -m wafer_scanner.scan.line_scan_runner \
        --config config/default.yaml \
        --x-start 20 --x-end 60 --fixed-y 80 \
        --run-name test_axis2_line_dryrun

若不给 ``--fixed-y``：mock 模式默认用 config.stage.fixed_y_mm 或 80.0；
真实 stage 模式读取当前 axis3 位置作为 fixed_y，并明确写日志「本次扫描不移动 axis3」。
"""
from __future__ import annotations

import sys
import csv
import argparse
from pathlib import Path
from typing import Dict, List, Optional

import yaml
import numpy as np

# 允许 ``python src/wafer_scanner/scan/line_scan_runner.py`` 直接运行。
_SRC_ROOT = Path(__file__).resolve().parents[2]
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from wafer_scanner.scan.line_scan_planner import make_axis2_line_views  # noqa: E402
from wafer_scanner.hardware.mock_stage import MockStage  # noqa: E402
from wafer_scanner.hardware.mock_camera import MockCamera  # noqa: E402
from wafer_scanner.hardware.camera_controller import (  # noqa: E402
    compute_image_stats, save_average_tif,
)
from wafer_scanner.processing.defect_finder.diff_builder import (  # noqa: E402
    save_diff_image, save_diff_png,
)

METADATA_FIELDS = [
    "view_id", "stage_x", "stage_y", "x_index", "x_offset",
    "A_path", "B_path", "D_path",
    "A_min", "A_max", "A_mean", "B_min", "B_max", "B_mean",
    "sat_ratio_A", "sat_ratio_B",
    "status", "error_message",
]


def load_config(path: str | Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_stage(config: dict):
    """根据 runtime.use_mock_stage 选择 MockStage 或 SMC600StageAdapter。"""
    if bool(config.get("runtime", {}).get("use_mock_stage", True)):
        return MockStage(config)
    from wafer_scanner.hardware.stage_adapter import SMC600StageAdapter
    return SMC600StageAdapter(config)


def build_camera(config: dict):
    """根据 runtime.use_mock_camera 选择 MockCamera 或 MicroManagerCamera。"""
    if bool(config.get("runtime", {}).get("use_mock_camera", True)):
        return MockCamera(config)
    from wafer_scanner.hardware.camera_controller import MicroManagerCamera
    return MicroManagerCamera(config)


def resolve_fixed_y(config: dict, stage, cli_fixed_y: Optional[float]) -> float:
    """确定本次扫描的固定 Y 高度（mm）。优先级：命令行 > config > 读取当前 axis3。"""
    if cli_fixed_y is not None:
        print(f"[runner] fixed_y 来自命令行：{cli_fixed_y:g} mm")
        return float(cli_fixed_y)

    cfg_fixed_y = config.get("stage", {}).get("fixed_y_mm", None)
    if cfg_fixed_y is not None:
        print(f"[runner] fixed_y 来自 config.stage.fixed_y_mm：{float(cfg_fixed_y):g} mm")
        return float(cfg_fixed_y)

    use_mock_stage = bool(config.get("runtime", {}).get("use_mock_stage", True))
    if use_mock_stage:
        print("[runner] fixed_y 未指定，mock 模式默认 80.0 mm")
        return 80.0

    # 真实 stage：读取当前 axis3 位置，作为 fixed_y，并明确不移动 axis3。
    axis_y = int(config.get("stage", {}).get("axis_y", 3))
    y_now = float(stage.get_position(axis_y))
    print(f"[runner] axis3 固定在当前位置 y={y_now:g} mm，本次扫描不移动 axis3。")
    return y_now


def _make_output_dirs(root_dir: str, run_name: str) -> Dict[str, Path]:
    run_dir = Path(root_dir) / run_name
    dirs = {
        "run": run_dir,
        "raw": run_dir / "raw",
        "diff": run_dir / "diff",
        "previews": run_dir / "previews",
        "logs": run_dir / "logs",
    }
    for p in dirs.values():
        p.mkdir(parents=True, exist_ok=True)
    return dirs


def run_line_scan(
    config: dict,
    x_start: float,
    x_end: float,
    run_name: str,
    cli_fixed_y: Optional[float] = None,
) -> dict:
    """执行一次 axis2 单行扫描。返回 {"views":..., "metadata_path":..., "run_dir":...}。"""
    stage_cfg = config.get("stage", {})
    cam_cfg = config.get("camera", {})
    img_cfg = config.get("image", {})
    out_cfg = config.get("output", {})

    axis_x = int(stage_cfg.get("axis_x", 2))
    axis_y = int(stage_cfg.get("axis_y", 3))
    pair_shift = float(stage_cfg.get("pair_shift_mm", 0.1))
    step_x = float(stage_cfg.get("step_x_mm", 5.0))
    settle_s = float(stage_cfg.get("settle_time_s", 0.5))
    ax_xmin = float(stage_cfg.get("axis_x_min_mm", 20.0))
    ax_xmax = float(stage_cfg.get("axis_x_max_mm", 60.0))
    ax_ymin = float(stage_cfg.get("axis_y_min_mm", 10.0))
    ax_ymax = float(stage_cfg.get("axis_y_max_mm", 150.0))

    frames = int(cam_cfg.get("frames", 500))
    exposure_ms = float(cam_cfg.get("exposure_ms", 150))
    sat_th = float(img_cfg.get("saturation_threshold", 4000))
    skip_sat = float(img_cfg.get("skip_saturation_ratio", 0.95))

    root_dir = str(out_cfg.get("root_dir", "H:/wafer_scan_runs"))
    save_A = bool(out_cfg.get("save_A", True))
    save_B = bool(out_cfg.get("save_B", True))
    save_D = bool(out_cfg.get("save_D", True))
    save_png = bool(out_cfg.get("save_preview_png", True))

    use_mock_stage = bool(config.get("runtime", {}).get("use_mock_stage", True))
    dry_run = bool(config.get("runtime", {}).get("dry_run", True))
    # 仅在真正连真实硬件时才 sleep 等待稳定，避免 dry-run/mock 拖慢。
    real_motion = (not use_mock_stage) and (not dry_run)

    stage = build_stage(config)
    camera = build_camera(config)

    stage.open()
    try:
        fixed_y = resolve_fixed_y(config, stage, cli_fixed_y)

        # 生成 view（会校验 fixed_y 范围并对越界 x 裁剪 + warning）。
        views = make_axis2_line_views(
            x_start_mm=x_start, x_end_mm=x_end, fixed_y_mm=fixed_y,
            step_x_mm=step_x, pair_shift_mm=pair_shift,
            axis_x_min_mm=ax_xmin, axis_x_max_mm=ax_xmax,
            axis_y_min_mm=ax_ymin, axis_y_max_mm=ax_ymax,
        )

        dirs = _make_output_dirs(root_dir, run_name)
        metadata_path = dirs["run"] / "metadata.csv"

        # 落盘所用 config，便于复现。
        with open(dirs["run"] / "config_used.yaml", "w", encoding="utf-8") as f:
            yaml.safe_dump(config, f, allow_unicode=True, sort_keys=False)

        n_view = len(views)
        n_shots = n_view * 2
        exp_total_s = n_shots * frames * exposure_ms / 1000.0
        print("=" * 64)
        print(f"[line_scan] run_name={run_name}")
        print(f"[line_scan] x_start={x_start:g} x_end={x_end:g} fixed_y={fixed_y:g} mm")
        print(f"[line_scan] step_x={step_x:g} mm  pair_shift={pair_shift:g} mm")
        print(f"[line_scan] view 数量={n_view}  预计拍照={n_shots} 张（每 view 2 张）")
        print(f"[line_scan] 每张平均 {frames} 帧 × {exposure_ms:g}ms")
        print(f"[line_scan] 预计纯曝光时间≈ {exp_total_s:.1f} s（{exp_total_s/60.0:.1f} min）")
        print(f"[line_scan] axis3 固定 y={fixed_y:g} mm，本次不移动 axis3")
        print(f"[line_scan] 输出目录：{dirs['run']}")
        print("=" * 64)

        camera.open()
        f_meta = open(metadata_path, "w", newline="", encoding="utf-8")
        writer = csv.DictWriter(f_meta, fieldnames=METADATA_FIELDS)
        writer.writeheader()
        f_meta.flush()

        try:
            for view in views:
                row = _scan_one_view(
                    view, stage, camera, dirs,
                    axis_x=axis_x, pair_shift=pair_shift,
                    frames=frames, exposure_ms=exposure_ms,
                    sat_th=sat_th, skip_sat=skip_sat,
                    settle_s=settle_s, real_motion=real_motion,
                    save_A=save_A, save_B=save_B, save_D=save_D, save_png=save_png,
                )
                writer.writerow(row)
                f_meta.flush()
        except KeyboardInterrupt:
            print("\n[line_scan] 收到 Ctrl+C，停止所有轴并保留已写 metadata。")
            try:
                stage.stop_all()
            finally:
                pass
        finally:
            f_meta.close()

        print(f"\n[line_scan] 完成/中断，metadata 写入：{metadata_path}")
        return {"views": views, "metadata_path": str(metadata_path), "run_dir": str(dirs["run"])}
    finally:
        try:
            camera.close()
        finally:
            stage.close()


def _scan_one_view(
    view: Dict, stage, camera, dirs: Dict[str, Path], *,
    axis_x: int, pair_shift: float, frames: int, exposure_ms: float,
    sat_th: float, skip_sat: float, settle_s: float, real_motion: bool,
    save_A: bool, save_B: bool, save_D: bool, save_png: bool,
) -> Dict:
    """扫描单个 view，返回一行 metadata（dict）。整个过程用 try/except 包住。"""
    import time

    vid = view["view_id"]
    x = view["stage_x"]
    y = view["stage_y"]
    row = {k: "" for k in METADATA_FIELDS}
    row.update({
        "view_id": vid, "stage_x": x, "stage_y": y,
        "x_index": view["x_index"], "x_offset": view["x_offset"],
        "status": "ok", "error_message": "",
    })

    a_tif = dirs["raw"] / f"view_{vid:04d}_A.tif"
    b_tif = dirs["raw"] / f"view_{vid:04d}_B.tif"
    d_tif = dirs["diff"] / f"view_{vid:04d}_D.tif"
    d_png = dirs["previews"] / f"view_{vid:04d}_D.png"

    print(f"\n--- view {vid:04d}: x={x:g} y={y:g} mm ---")
    try:
        # 1) 移到 base x（只动 axis2；axis3 不动）
        stage.move_abs(axis_x, x)
        if real_motion:
            time.sleep(settle_s)

        # 2) 拍 A 平均图
        A = camera.capture_average(exposure_ms=exposure_ms, frames=frames).astype(np.float32)
        stats_a = compute_image_stats(A, sat_th)
        row.update({
            "A_min": stats_a["min"], "A_max": stats_a["max"], "A_mean": stats_a["mean"],
            "sat_ratio_A": stats_a["sat_ratio"],
        })
        if save_A:
            row["A_path"] = save_average_tif(a_tif, A)

        # 3) 过曝判定：A 饱和占比过高 -> 视为晶圆外，跳过 B
        if stats_a["sat_ratio"] > skip_sat:
            row["status"] = "skipped_outside_wafer"
            print(f"[view {vid:04d}] sat_ratio_A={stats_a['sat_ratio']:.3f} > "
                  f"{skip_sat:g}，判定晶圆外，跳过 B。")
            return row

        # 4) 移到 x + pair_shift，拍 B
        stage.move_abs(axis_x, x + pair_shift)
        if real_motion:
            time.sleep(settle_s)
        B = camera.capture_average(exposure_ms=exposure_ms, frames=frames).astype(np.float32)
        stats_b = compute_image_stats(B, sat_th)
        row.update({
            "B_min": stats_b["min"], "B_max": stats_b["max"], "B_mean": stats_b["mean"],
            "sat_ratio_B": stats_b["sat_ratio"],
        })
        if save_B:
            row["B_path"] = save_average_tif(b_tif, B)

        # 5) D = B - A（float32），保存差分与 preview
        D = B - A
        if save_D:
            save_diff_image(d_tif, D)
            row["D_path"] = str(d_tif)
        if save_png:
            save_diff_png(d_png, D)

        print(f"[view {vid:04d}] A/B/D 完成 "
              f"A(mean={stats_a['mean']:.1f}) B(mean={stats_b['mean']:.1f})")
        return row
    except KeyboardInterrupt:
        # 交给上层统一处理（stop_all + 保留 metadata）。
        raise
    except Exception as exc:  # noqa: BLE001 - 单 view 失败不应中断整行扫描
        row["status"] = "error"
        row["error_message"] = repr(exc)
        print(f"[view {vid:04d}] 失败：{exc!r}")
        return row


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="碳化硅晶圆 axis2 单行水平自动扫描（第一版，固定 axis3）。",
    )
    p.add_argument("--config", default="config/default.yaml",
                   help="YAML 配置文件路径（默认 config/default.yaml）")
    p.add_argument("--x-start", type=float, default=None,
                   help="扫描行起点 X（mm）；默认用 config.stage.axis_x_min_mm")
    p.add_argument("--x-end", type=float, default=None,
                   help="扫描行终点 X（mm）；默认用 config.stage.axis_x_max_mm")
    p.add_argument("--fixed-y", type=float, default=None,
                   help="固定 Y 高度（mm）；不给则用 config 或读取当前 axis3 位置")
    p.add_argument("--run-name", default="axis2_line_run",
                   help="本次运行名称（输出子目录名）")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    config = load_config(args.config)
    stage_cfg = config.get("stage", {})
    x_start = args.x_start if args.x_start is not None else float(stage_cfg.get("axis_x_min_mm", 20.0))
    x_end = args.x_end if args.x_end is not None else float(stage_cfg.get("axis_x_max_mm", 60.0))
    run_line_scan(config, x_start, x_end, args.run_name, cli_fixed_y=args.fixed_y)


if __name__ == "__main__":
    main()
