import os
import queue
import threading
import traceback
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

try:
    import numpy as np
    import tifffile
except Exception as exc:  # pragma: no cover - shown in GUI at runtime
    np = None
    tifffile = None
    IMPORT_ERROR = exc
else:
    IMPORT_ERROR = None


APP_TITLE = "TIF Stack 平均工具"
SUPPORTED_SUFFIXES = {".tif", ".tiff"}


def find_tif_jobs(
    input_root: Path,
    output_root: Path,
    recursive: bool,
    include_root: bool,
) -> Tuple[List[Dict[str, Path]], List[str]]:
    folders = []
    if include_root:
        folders.append(input_root)

    if recursive:
        folders.extend(path for path in input_root.rglob("*") if path.is_dir())
    else:
        folders.extend(path for path in input_root.iterdir() if path.is_dir())

    jobs: List[Dict[str, Path]] = []
    warnings: List[str] = []

    for folder in sorted(set(folders), key=lambda p: str(p).lower()):
        tif_files = sorted(
            (
                path
                for path in folder.iterdir()
                if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES
            ),
            key=lambda p: p.name.lower(),
        )

        if not tif_files:
            continue

        if len(tif_files) > 1:
            warnings.append(f"跳过：{folder} 中有多个 tif 文件，请保持每个文件夹只有一个。")
            continue

        source = tif_files[0]
        try:
            relative_folder = folder.relative_to(input_root)
        except ValueError:
            relative_folder = Path(folder.name)

        if relative_folder == Path("."):
            output_name = f"{source.stem}_avg.tif"
        else:
            safe_prefix = "_".join(relative_folder.parts)
            output_name = f"{safe_prefix}_{source.stem}_avg.tif"

        jobs.append(
            {
                "folder": folder,
                "source": source,
                "output": output_root / output_name,
            }
        )

    return jobs, warnings


def _coerce_average_to_dtype(avg: "np.ndarray", dtype: "np.dtype") -> "np.ndarray":
    dtype = np.dtype(dtype)
    if np.issubdtype(dtype, np.integer):
        info = np.iinfo(dtype)
        return np.clip(np.rint(avg), info.min, info.max).astype(dtype)
    if np.issubdtype(dtype, np.floating):
        return avg.astype(dtype)
    return avg.astype(np.float32)


def average_tif_stack(
    source: Path,
    output: Path,
    output_mode: str,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> Tuple[int, Tuple[int, ...], str]:
    if tifffile is None or np is None:
        raise RuntimeError(f"缺少必要库：{IMPORT_ERROR}")

    with tifffile.TiffFile(str(source)) as tif:
        if len(tif.pages) > 1:
            frame_count = len(tif.pages)
            first_frame = tif.pages[0].asarray()
            if first_frame.ndim < 2:
                raise ValueError(f"无法识别图像尺寸：shape={first_frame.shape}")

            sum_image = np.asarray(first_frame, dtype=np.float64)
            source_dtype = first_frame.dtype

            if progress_callback:
                progress_callback(1, frame_count)

            for index in range(1, frame_count):
                frame = tif.pages[index].asarray()
                if frame.shape != first_frame.shape:
                    raise ValueError(
                        f"第 {index + 1} 张尺寸 {frame.shape} 与第一张 {first_frame.shape} 不一致"
                    )
                sum_image += frame
                if progress_callback:
                    progress_callback(index + 1, frame_count)
        else:
            series = tif.series[0]
            shape = series.shape
            axes = series.axes

            if len(shape) < 2:
                raise ValueError(f"无法识别图像尺寸：shape={shape}, axes={axes}")

            data = np.asarray(series.asarray())
            source_dtype = data.dtype

            if data.ndim == 2:
                frame_count = 1
                sum_image = data.astype(np.float64)
                if progress_callback:
                    progress_callback(1, frame_count)
            else:
                frame_count = data.shape[0]
                first_frame = data[0]
                sum_image = np.asarray(first_frame, dtype=np.float64)
                if progress_callback:
                    progress_callback(1, frame_count)

                for index in range(1, frame_count):
                    frame = data[index]
                    if frame.shape != first_frame.shape:
                        raise ValueError(
                            f"第 {index + 1} 张尺寸 {frame.shape} 与第一张 {first_frame.shape} 不一致"
                        )
                    sum_image += frame
                    if progress_callback:
                        progress_callback(index + 1, frame_count)

    avg = sum_image / frame_count

    if output_mode == "float32":
        result = avg.astype(np.float32)
        dtype_label = "float32"
    else:
        result = _coerce_average_to_dtype(avg, source_dtype)
        dtype_label = str(result.dtype)

    output.parent.mkdir(parents=True, exist_ok=True)
    tifffile.imwrite(str(output), result, photometric="minisblack")
    return frame_count, tuple(result.shape), dtype_label


class AverageTifApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("860x620")
        self.minsize(760, 540)

        self.input_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.recursive_var = tk.BooleanVar(value=False)
        self.include_root_var = tk.BooleanVar(value=False)
        self.output_mode_var = tk.StringVar(value="same")
        self.status_var = tk.StringVar(value="请选择输入目录和输出目录。")

        self.worker: Optional[threading.Thread] = None
        self.stop_requested = threading.Event()
        self.events: "queue.Queue[Tuple[str, object]]" = queue.Queue()

        self._build_ui()
        self.after(100, self._poll_events)

        if IMPORT_ERROR is not None:
            messagebox.showerror(
                "缺少必要库",
                "需要安装 numpy 和 tifffile。\n\n"
                "可在命令行运行：\npython -m pip install numpy tifffile\n\n"
                f"当前错误：{IMPORT_ERROR}",
            )

    def _build_ui(self) -> None:
        outer = ttk.Frame(self, padding=18)
        outer.pack(fill=tk.BOTH, expand=True)
        outer.columnconfigure(1, weight=1)
        outer.rowconfigure(6, weight=1)

        title = ttk.Label(outer, text=APP_TITLE, font=("", 16, "bold"))
        title.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 14))

        ttk.Label(outer, text="输入根目录").grid(row=1, column=0, sticky="w", pady=6)
        ttk.Entry(outer, textvariable=self.input_var).grid(
            row=1, column=1, sticky="ew", padx=(10, 8), pady=6
        )
        ttk.Button(outer, text="选择...", command=self._choose_input).grid(
            row=1, column=2, sticky="e", pady=6
        )

        ttk.Label(outer, text="输出目录").grid(row=2, column=0, sticky="w", pady=6)
        ttk.Entry(outer, textvariable=self.output_var).grid(
            row=2, column=1, sticky="ew", padx=(10, 8), pady=6
        )
        ttk.Button(outer, text="选择...", command=self._choose_output).grid(
            row=2, column=2, sticky="e", pady=6
        )

        options = ttk.LabelFrame(outer, text="处理选项", padding=12)
        options.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(10, 8))
        options.columnconfigure(0, weight=1)
        options.columnconfigure(1, weight=1)

        ttk.Checkbutton(
            options,
            text="搜索所有下级文件夹",
            variable=self.recursive_var,
        ).grid(row=0, column=0, sticky="w", pady=3)
        ttk.Checkbutton(
            options,
            text="也处理输入根目录中的 tif",
            variable=self.include_root_var,
        ).grid(row=0, column=1, sticky="w", pady=3)

        ttk.Label(options, text="输出像素格式").grid(row=1, column=0, sticky="w", pady=(10, 3))
        mode_box = ttk.Frame(options)
        mode_box.grid(row=1, column=1, sticky="w", pady=(10, 3))
        ttk.Radiobutton(
            mode_box,
            text="和原图一致（四舍五入）",
            value="same",
            variable=self.output_mode_var,
        ).pack(side=tk.LEFT, padx=(0, 18))
        ttk.Radiobutton(
            mode_box,
            text="32 位小数（保留平均值）",
            value="float32",
            variable=self.output_mode_var,
        ).pack(side=tk.LEFT)

        controls = ttk.Frame(outer)
        controls.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(8, 8))
        controls.columnconfigure(1, weight=1)

        self.start_button = ttk.Button(controls, text="开始处理", command=self._start)
        self.start_button.grid(row=0, column=0, sticky="w")
        self.stop_button = ttk.Button(
            controls, text="停止", command=self._request_stop, state=tk.DISABLED
        )
        self.stop_button.grid(row=0, column=1, sticky="w", padx=(10, 0))

        self.overall_progress = ttk.Progressbar(outer, mode="determinate")
        self.overall_progress.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(4, 2))

        self.log = tk.Text(outer, height=18, wrap="word", state=tk.DISABLED)
        self.log.grid(row=6, column=0, columnspan=3, sticky="nsew", pady=(10, 8))
        scroll = ttk.Scrollbar(outer, command=self.log.yview)
        scroll.grid(row=6, column=3, sticky="ns", pady=(10, 8))
        self.log.configure(yscrollcommand=scroll.set)

        status = ttk.Label(outer, textvariable=self.status_var, anchor="w")
        status.grid(row=7, column=0, columnspan=3, sticky="ew")

    def _choose_input(self) -> None:
        path = filedialog.askdirectory(title="选择包含多个子文件夹的根目录")
        if path:
            self.input_var.set(path)

    def _choose_output(self) -> None:
        path = filedialog.askdirectory(title="选择平均图保存目录")
        if path:
            self.output_var.set(path)

    def _log(self, text: str) -> None:
        self.log.configure(state=tk.NORMAL)
        self.log.insert(tk.END, text + "\n")
        self.log.see(tk.END)
        self.log.configure(state=tk.DISABLED)

    def _set_running(self, running: bool) -> None:
        self.start_button.configure(state=tk.DISABLED if running else tk.NORMAL)
        self.stop_button.configure(state=tk.NORMAL if running else tk.DISABLED)

    def _validate_paths(self) -> Optional[Tuple[Path, Path]]:
        input_text = self.input_var.get().strip()
        output_text = self.output_var.get().strip()

        if not input_text:
            messagebox.showwarning("缺少输入目录", "请先选择输入根目录。")
            return None
        if not output_text:
            messagebox.showwarning("缺少输出目录", "请先选择输出目录。")
            return None

        input_root = Path(input_text)
        output_root = Path(output_text)

        if not input_root.exists() or not input_root.is_dir():
            messagebox.showerror("输入目录无效", "输入根目录不存在或不是文件夹。")
            return None

        return input_root, output_root

    def _start(self) -> None:
        if self.worker and self.worker.is_alive():
            return

        paths = self._validate_paths()
        if paths is None:
            return

        if IMPORT_ERROR is not None:
            messagebox.showerror("缺少必要库", f"无法开始处理：{IMPORT_ERROR}")
            return

        input_root, output_root = paths
        self.stop_requested.clear()
        self.overall_progress["value"] = 0
        self.status_var.set("正在扫描 tif 文件...")
        self._set_running(True)
        self._log("")
        self._log(f"输入目录：{input_root}")
        self._log(f"输出目录：{output_root}")

        self.worker = threading.Thread(
            target=self._run_jobs,
            args=(
                input_root,
                output_root,
                self.recursive_var.get(),
                self.include_root_var.get(),
                self.output_mode_var.get(),
            ),
            daemon=True,
        )
        self.worker.start()

    def _request_stop(self) -> None:
        self.stop_requested.set()
        self.stop_button.configure(state=tk.DISABLED)
        self.status_var.set("正在停止；当前文件处理完成后会退出。")

    def _run_jobs(
        self,
        input_root: Path,
        output_root: Path,
        recursive: bool,
        include_root: bool,
        output_mode: str,
    ) -> None:
        try:
            jobs, warnings = find_tif_jobs(input_root, output_root, recursive, include_root)
            self.events.put(("scan_done", (len(jobs), warnings)))

            if not jobs:
                self.events.put(("done", {"ok": 0, "failed": 0, "stopped": False}))
                return

            ok = 0
            failed = 0
            total = len(jobs)

            for job_index, job in enumerate(jobs, start=1):
                if self.stop_requested.is_set():
                    self.events.put(
                        ("done", {"ok": ok, "failed": failed, "stopped": True})
                    )
                    return

                source = job["source"]
                output = job["output"]
                self.events.put(("job_start", (job_index, total, source, output)))

                def on_frame(done_frames: int, total_frames: int) -> None:
                    self.events.put(
                        (
                            "frame_progress",
                            (job_index, total, done_frames, total_frames, source.name),
                        )
                    )

                try:
                    frames, shape, dtype_label = average_tif_stack(
                        source, output, output_mode, on_frame
                    )
                except Exception as exc:
                    failed += 1
                    self.events.put(
                        (
                            "job_error",
                            (
                                source,
                                exc,
                                traceback.format_exc(limit=3),
                            ),
                        )
                    )
                else:
                    ok += 1
                    self.events.put(("job_done", (source, output, frames, shape, dtype_label)))

            self.events.put(("done", {"ok": ok, "failed": failed, "stopped": False}))
        except Exception as exc:
            self.events.put(("fatal", (exc, traceback.format_exc())))

    def _poll_events(self) -> None:
        try:
            while True:
                event, payload = self.events.get_nowait()
                self._handle_event(event, payload)
        except queue.Empty:
            pass

        self.after(100, self._poll_events)

    def _handle_event(self, event: str, payload: object) -> None:
        if event == "scan_done":
            count, warnings = payload  # type: ignore[misc]
            self.overall_progress["maximum"] = max(count, 1)
            self.overall_progress["value"] = 0
            self._log(f"找到 {count} 个可处理的 tif stack。")
            for warning in warnings:
                self._log(warning)
            self.status_var.set(f"找到 {count} 个任务。")

        elif event == "job_start":
            job_index, total, source, output = payload  # type: ignore[misc]
            self._log(f"[{job_index}/{total}] 处理：{source}")
            self._log(f"    输出：{output}")
            self.status_var.set(f"正在处理 {job_index}/{total}：{Path(source).name}")

        elif event == "frame_progress":
            job_index, total, done_frames, total_frames, name = payload  # type: ignore[misc]
            completed_jobs = job_index - 1
            fraction = done_frames / max(total_frames, 1)
            self.overall_progress["value"] = completed_jobs + fraction
            self.status_var.set(
                f"正在处理 {job_index}/{total}：{name}，帧 {done_frames}/{total_frames}"
            )

        elif event == "job_done":
            source, output, frames, shape, dtype_label = payload  # type: ignore[misc]
            self._log(
                f"    完成：{Path(source).name}，平均 {frames} 帧，"
                f"输出尺寸 {shape}，格式 {dtype_label}"
            )
            self._log(f"    已保存：{output}")

        elif event == "job_error":
            source, exc, detail = payload  # type: ignore[misc]
            self._log(f"    失败：{source}")
            self._log(f"    原因：{exc}")
            self._log(str(detail).rstrip())

        elif event == "done":
            result = payload  # type: ignore[assignment]
            self._set_running(False)
            stopped = result["stopped"]
            ok = result["ok"]
            failed = result["failed"]
            if stopped:
                self.status_var.set(f"已停止。成功 {ok} 个，失败 {failed} 个。")
                self._log(f"已停止。成功 {ok} 个，失败 {failed} 个。")
            else:
                self.overall_progress["value"] = self.overall_progress["maximum"]
                self.status_var.set(f"完成。成功 {ok} 个，失败 {failed} 个。")
                self._log(f"全部完成。成功 {ok} 个，失败 {failed} 个。")
                messagebox.showinfo("处理完成", f"成功 {ok} 个，失败 {failed} 个。")

        elif event == "fatal":
            exc, detail = payload  # type: ignore[misc]
            self._set_running(False)
            self.status_var.set("处理异常中止。")
            self._log(f"处理异常中止：{exc}")
            self._log(str(detail).rstrip())
            messagebox.showerror("处理异常中止", str(exc))


def main() -> None:
    app = AverageTifApp()
    app.mainloop()


if __name__ == "__main__":
    main()
