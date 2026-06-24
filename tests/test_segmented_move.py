"""长距离移动分段的测试：plan_segment_targets 与 MockStage 分段行为。

可用 pytest 运行，也可直接 ``python tests/test_segmented_move.py`` 运行。
"""
import sys
from pathlib import Path

_SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from wafer_scanner.hardware.segmented_move import plan_segment_targets
from wafer_scanner.hardware.mock_stage import MockStage


def test_plan_basic_20mm():
    targets = plan_segment_targets(0.0, 20.0, 4.5)
    # 20/4.5 -> 4 个满段(4.5,9,13.5,18) + 终点 20
    assert targets == [4.5, 9.0, 13.5, 18.0, 20.0]
    # 每段位移 <= 4.5
    prev = 0.0
    for t in targets:
        assert abs(t - prev) <= 4.5 + 1e-9
        prev = t
    assert abs(targets[-1] - 20.0) < 1e-9


def test_plan_negative_direction():
    targets = plan_segment_targets(20.0, 0.0, 4.5)
    assert targets[-1] == 0.0
    prev = 20.0
    for t in targets:
        assert abs(t - prev) <= 4.5 + 1e-9
        prev = t


def test_plan_exact_multiple_no_duplicate_endpoint():
    targets = plan_segment_targets(0.0, 9.0, 4.5)
    assert targets == [4.5, 9.0]  # 不应出现重复的 9.0


def test_plan_within_one_segment():
    assert plan_segment_targets(20.0, 23.0, 4.5) == [23.0]


def test_plan_no_segmentation_when_disabled():
    assert plan_segment_targets(0.0, 20.0, None) == [20.0]
    assert plan_segment_targets(0.0, 20.0, 0) == [20.0]


def test_mock_stage_segments_and_final_position():
    cfg = {"stage": {"allowed_axes": [2, 3], "safe_segment_mm": {"2": 4.5, "3": 4.5}}}
    stage = MockStage(cfg)
    stage.open()
    stage.move_abs(2, 20.0)
    # 不管分几段，最终位置必须精确到位
    assert abs(stage.get_position(2) - 20.0) < 1e-9


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} 个测试全部通过")


if __name__ == "__main__":
    _run_all()
