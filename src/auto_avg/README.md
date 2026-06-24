# TIF Stack 平均工具

这个小工具用于批量处理多个文件夹中的 `.tif/.tiff` stack：每个 stack 按帧求平均，输出为一张新的 `.tif`。

## 使用方法

1. 运行：

   ```powershell
   python auto_avg_tif_gui.py
   ```

   也可以直接双击 `run_tif_average_gui.bat`。

2. 在窗口中选择：
   - **输入根目录**：里面放很多子文件夹，每个子文件夹里放一个 tif stack。
   - **输出目录**：平均后的 tif 会保存到这里。
   - **输出像素格式**：普通情况选“和原图一致”；如果需要保留小数平均值，选“32 位小数”。

3. 点击 **开始处理**。

## 文件命名

输出文件名会使用子文件夹名和原始 tif 文件名，例如：

```text
样品A\stack.tif -> 样品A_stack_avg.tif
```

如果某个文件夹里有多个 tif 文件，工具会跳过该文件夹并在日志里提示，避免普通用户误选错文件。

## 依赖

需要 Python，并安装：

```powershell
python -m pip install numpy tifffile
```

当前环境已经检测到 `numpy` 和 `tifffile` 可用。
