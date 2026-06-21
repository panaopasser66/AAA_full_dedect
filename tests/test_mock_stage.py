"""MockStage 的测试：绝对/相对移动后的位置更新正确。

可用 pytest 运行，也可直接 ``python tests/test_mock_stage.py`` 运行。
"""
import sys
from pathlib import Path

_SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from wafer_scanner.hardware.mock_stage import MockStage

CONFIG = {"stage": {"allowed_axes": [2, 3]}}


def _new_stage():
    stage = MockStage(CONFIG)
    stage.open()
    return stage


def test_initial_positions_zero():
    stage = _new_stage()
    assert stage.get_position(2) == 0.0
    assert stage.get_position(3) == 0.0


def test_move_abs_updates_position():
    stage = _new_stage()
    stage.move_abs(2, 10.0)
    stage.move_abs(3, 7.5)
    assert stage.get_position(2) == 10.0
    assert stage.get_position(3) == 7.5
    # 绝对移动是「设定」而非累加：再次绝对移动覆盖旧值
    stage.move_abs(2, 3.0)
    assert stage.get_position(2) == 3.0


def test_move_rel_accumulates():
    stage = _new_stage()
    stage.move_abs(2, 5.0)
    stage.move_rel(2, 0.1)
    assert abs(stage.get_position(2) - 5.1) < 1e-9
    stage.move_rel(2, -2.0)
    assert abs(stage.get_position(2) - 3.1) < 1e-9


def test_abs_then_pair_shift():
    # 模拟扫描里 A->B 的 0.1mm 微移：x 与 x+0.1 用绝对坐标
    stage = _new_stage()
    x = 12.0
    stage.move_abs(2, x)
    assert stage.get_position(2) == 12.0
    stage.move_abs(2, x + 0.1)
    assert abs(stage.get_position(2) - 12.1) < 1e-9


def test_disallowed_axis_raises():
    stage = _new_stage()
    raised = False
    try:
        stage.move_abs(0, 1.0)
    except ValueError:
        raised = True
    assert raised, "对不允许的轴应抛 ValueError"


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} 个测试全部通过")


if __name__ == "__main__":
    _run_all()
