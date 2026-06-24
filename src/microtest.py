from pycromanager import Core
import numpy as np
import tifffile as tiff
from pathlib import Path

save_dir = Path(r"C:\Users\admin\Desktop\micro_test_output")
save_dir.mkdir(parents=True, exist_ok=True)

core = Core()

print("Connected to Micro-Manager")
print(core.get_version_info())
print("Camera:", core.get_camera_device())

# 设置曝光，单位一般是 ms
core.set_exposure(200)

# 拍照
core.snap_image()
tagged = core.get_tagged_image()

h = int(tagged.tags["Height"])
w = int(tagged.tags["Width"])

img = np.reshape(tagged.pix, (h, w)).astype(np.uint16)

out_path = save_dir / "test_snap.tif"
tiff.imwrite(out_path, img)

print("Saved:", out_path)
print("shape:", img.shape)
print("dtype:", img.dtype)
print("min/max/mean:", img.min(), img.max(), img.mean())