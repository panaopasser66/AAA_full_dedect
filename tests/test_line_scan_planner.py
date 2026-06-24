"""line_scan_planner.make_axis2_line_views 的测试。

可用 pytest 运行，也可直接 ``python tests/test_line_scan_planner.py`` 运行。
"""
import sys
from pathlib import Path

_SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from wafer_scanner.scan.line_scan_planner import make_axis2_line_views

# axis2 范围 20-60，axis3 范围 10-150（与 config 一致）
AXIS = dict(axis_x_min_mm=20.0, axis_x_max_mm=60.0,
            axis_y_min_mm=10.0, axis_y_max_mm=150.0)


def test_views_within_axis2_range_full_line():
    views = make_axis2_line_views(
        x_start_mm=20, x_end_mm=60, fixed_y_mm=80,
        step_x_mm=5, pair_shift_mm=0.1, **AXIS)
    assert len(views) >= 1
    for v in views:
        assert 20.0 <= v["stage_x"] <= 60.0
        # B 位置（x + pair_shift）也必须 <= 60
        assert v["stage_x"] + 0.1 <= 60.0 + 1e-9
        assert v["stage_y"] == 80.0
    # view_id / x_index 连续从 0 开始
    assert [v["view_id"] for v in views] == list(range(len(views)))


def test_no_view_with_b_exceeding_max():
    # x_end 故意给 60：末点不能让 x+pair_shift 越过 60
    views = make_axis2_line_views(
        x_start_mm=20, x_end_mm=60, fixed_y_mm=80,
        step_x_mm=5, pair_shift_mm=0.1, **AXIS)
    assert all(v["stage_x"] + 0.1 <= 60.0 + 1e-9 for v in views)
    assert max(v["stage_x"] for v in views) <= 60.0 - 0.1 + 1e-9


def test_short_line_three_views():
    views = make_axis2_line_views(
        x_start_mm=20, x_end_mm=30, fixed_y_mm=80,
        step_x_mm=5, pair_shift_mm=0.1, **AXIS)
    assert [v["stage_x"] for v in views] == [20.0, 25.0, 30.0]
    assert [v["x_offset"] for v in views] == [0.0, 5.0, 10.0]


def test_fixed_y_out_of_range_raises():
    for bad_y in (5.0, 200.0):
        raised = False
        try:
            make_axis2_line_views(
                x_start_mm=20, x_end_mm=30, fixed_y_mm=bad_y,
                step_x_mm=5, pair_shift_mm=0.1, **AXIS)
        except ValueError:
            raised = True
        assert raised, f"fixed_y={bad_y} 超出 10-150 应抛 ValueError"


def test_x_start_clipped_with_warning(capsys=None):
    # x_start=10 越下界，应裁剪到 20；x_end=70 越上界，应裁剪到 59.9
    views = make_axis2_line_views(
        x_start_mm=10, x_end_mm=70, fixed_y_mm=80,
        step_x_mm=5, pair_shift_mm=0.1, **AXIS)
    assert min(v["stage_x"] for v in views) >= 20.0 - 1e-9
    assert all(v["stage_x"] + 0.1 <= 60.0 + 1e-9 for v in views)


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} 个测试全部通过")


if __name__ == "__main__":
    _run_all()
