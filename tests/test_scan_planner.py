"""scan_planner.make_grid 的测试：view 数量与坐标正确性。

可用 pytest 运行，也可直接 ``python tests/test_scan_planner.py`` 运行。
"""
import sys
from pathlib import Path

# 把 src 加入路径，便于直接运行。
_SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from wafer_scanner.scan.scan_planner import make_grid


def test_grid_count_3x3():
    views = make_grid(0, 20, 0, 15, 10, 7.5)
    assert len(views) == 9
    # view_id 连续且从 0 开始
    assert [v["view_id"] for v in views] == list(range(9))


def test_grid_coordinates_and_order():
    views = make_grid(0, 20, 0, 15, 10, 7.5)
    coords = [(v["x"], v["y"]) for v in views]
    expected = [
        (0.0, 0.0), (10.0, 0.0), (20.0, 0.0),
        (0.0, 7.5), (10.0, 7.5), (20.0, 7.5),
        (0.0, 15.0), (10.0, 15.0), (20.0, 15.0),
    ]
    assert coords == expected


def test_grid_endpoints_included_non_integer_step():
    # 区间不是步距整数倍时，末端点 x_max/y_max 仍应被包含。
    views = make_grid(0, 25, 0, 10, 10, 10)
    xs = sorted({v["x"] for v in views})
    ys = sorted({v["y"] for v in views})
    assert xs == [0.0, 10.0, 20.0, 25.0]
    assert ys == [0.0, 10.0]
    assert len(views) == 4 * 2


def test_single_point_when_zero_extent():
    views = make_grid(5, 5, 3, 3, 10, 10)
    assert views == [{"view_id": 0, "x": 5.0, "y": 3.0}]


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} 个测试全部通过")


if __name__ == "__main__":
    _run_all()
