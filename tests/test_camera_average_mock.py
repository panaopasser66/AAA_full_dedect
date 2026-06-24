"""MockCamera.capture_average 的测试：shape / dtype / 饱和分支。

可用 pytest 运行，也可直接 ``python tests/test_camera_average_mock.py`` 运行。
"""
import sys
from pathlib import Path

import numpy as np

_SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from wafer_scanner.hardware.mock_camera import MockCamera
from wafer_scanner.hardware.camera_controller import compute_image_stats

CONFIG = {
    "camera": {"exposure_ms": 150, "frames": 10},
    "image": {"width": 64, "height": 48, "saturation_threshold": 4000},
}


def _cam():
    cam = MockCamera(CONFIG)
    cam.open()
    return cam


def test_shape_and_dtype():
    cam = _cam()
    img = cam.capture_average(frames=10)
    assert img.shape == (48, 64)
    assert img.dtype == np.uint16


def test_normal_image_not_saturated():
    cam = _cam()
    img = cam.capture_average()
    stats = compute_image_stats(img, CONFIG["image"]["saturation_threshold"])
    # 正常合成图远低于过曝阈值
    assert stats["max"] < 4000
    assert stats["sat_ratio"] == 0.0


def test_saturated_image_high_ratio():
    cam = _cam()
    img = cam.capture_average(saturate=True)
    stats = compute_image_stats(img, CONFIG["image"]["saturation_threshold"])
    assert stats["sat_ratio"] > 0.95


def test_frames_override():
    cam = _cam()
    # frames 改成 1 也应正常返回同形状（mock 不真正按帧累加，只验证接口）
    img = cam.capture_average(frames=1)
    assert img.shape == (48, 64)
    assert img.dtype == np.uint16


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} 个测试全部通过")


if __name__ == "__main__":
    _run_all()
