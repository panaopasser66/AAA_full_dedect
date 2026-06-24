"""line_scan_runner 的 dry-run 端到端测试。

用 MockStage + MockCamera，输出写到临时目录（不碰 H 盘），验证：
* 短线 x=20..30 生成 3 个 view；
* 完成后 metadata.csv 含表头 + 3 行数据；
* A/B/D 图与 preview、config_used.yaml 落盘。

可用 pytest 运行，也可直接 ``python tests/test_line_scan_runner_dryrun.py`` 运行。
"""
import sys
import csv
import tempfile
from pathlib import Path

_SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from wafer_scanner.scan.line_scan_runner import run_line_scan, METADATA_FIELDS


def _config(tmp_root: str) -> dict:
    return {
        "runtime": {"dry_run": True, "use_mock_stage": True, "use_mock_camera": True},
        "scan": {"mode": "horizontal_line_axis2_only"},
        "stage": {
            "axis_x": 2, "axis_y": 3,
            "axis_x_min_mm": 20.0, "axis_x_max_mm": 60.0,
            "axis_y_min_mm": 10.0, "axis_y_max_mm": 150.0,
            "pair_shift_mm": 0.1, "step_x_mm": 5.0,
            "settle_time_s": 0.0, "allowed_axes": [2, 3],
            "max_single_move_mm": {"2": 12.0, "3": 9.0},
            "safe_segment_mm": {"2": 4.5, "3": 4.5},
        },
        "camera": {"exposure_ms": 150, "frames": 3, "retry_count": 3, "retry_sleep_s": 0.5},
        "image": {"width": 64, "height": 48, "saturation_threshold": 4000,
                  "skip_saturation_ratio": 0.95},
        "output": {"root_dir": tmp_root, "save_A": True, "save_B": True,
                   "save_D": True, "save_preview_png": True},
    }


def test_short_line_three_views_and_outputs():
    tmp_root = tempfile.mkdtemp(prefix="wafer_test_")
    cfg = _config(tmp_root)
    result = run_line_scan(cfg, x_start=20, x_end=30, run_name="dryrun3",
                           cli_fixed_y=80.0)

    assert len(result["views"]) == 3
    run_dir = Path(result["run_dir"])
    assert run_dir.exists()

    # metadata：表头 + 3 行
    with open(result["metadata_path"], newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 3
    assert list(rows[0].keys()) == METADATA_FIELDS
    assert [int(r["view_id"]) for r in rows] == [0, 1, 2]
    assert all(r["status"] == "ok" for r in rows)
    # 正常合成图不应被判定为晶圆外
    assert all(float(r["sat_ratio_A"]) == 0.0 for r in rows)

    # 文件落盘
    assert (run_dir / "config_used.yaml").exists()
    for vid in range(3):
        assert (run_dir / "raw" / f"view_{vid:04d}_A.tif").exists()
        assert (run_dir / "raw" / f"view_{vid:04d}_B.tif").exists()
        assert (run_dir / "diff" / f"view_{vid:04d}_D.tif").exists()
        assert (run_dir / "previews" / f"view_{vid:04d}_D.png").exists()


def test_default_fixed_y_in_mock():
    tmp_root = tempfile.mkdtemp(prefix="wafer_test_")
    cfg = _config(tmp_root)
    cfg["stage"]["fixed_y_mm"] = None  # 不给 -> mock 默认 80
    result = run_line_scan(cfg, x_start=20, x_end=25, run_name="defaulty",
                           cli_fixed_y=None)
    assert all(v["stage_y"] == 80.0 for v in result["views"])


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} 个测试全部通过")


if __name__ == "__main__":
    _run_all()
