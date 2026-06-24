"""SMC600 控制卡图形界面（基于 smc600_controller.py，只依赖 LTSMC.dll）。

设计要点
--------
* 所有控制器 / DLL 访问（含位置轮询）都串行跑在一个后台工作线程上：
  - 界面主线程永不阻塞，不会卡死或转圈；
  - 单线程串行调用 DLL，避免多线程并发访问控制卡。
* 主线程 <-> 工作线程通过两个队列通信：
  - cmd_q：主线程投递「命令」（一个 fn(worker)->result 的闭包）；
  - out_q：工作线程回传结果 / 轮询快照 / 日志，主线程用 after() 定时排空并刷新界面。
* 移动 / 回零一律 wait=False（非阻塞），工作线程不会被长时间占住，
  «全部停止 / 急停» 投递后能在一个命令周期内插队执行。
* 每轴单位与脉冲当量已在 AXIS_CONFIG 中固定，界面里输入的都是用户单位（mm / degree）。
* «仿真(DRY_RUN)» 勾选：勾上则不连真硬件，只在控制台打印将要调用的 DLL 函数。
"""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
from datetime import datetime

from smc600_controller import (
    SMC600Controller,
    AXIS_CONFIG,
    MAX_SINGLE_MOVE,
    SmcError,
)

POLL_MS = 200          # 位置 / 信号刷新间隔
DRAIN_MS = 40          # 主线程排空回传队列的间隔
BAD_SIGNALS = ("ALM", "EL+", "EL-", "EMG")   # 视为危险的信号位


# --------------------------------------------------------------------------- #
# 工作线程：所有控制器访问都在这里串行执行
# --------------------------------------------------------------------------- #
class ControllerWorker(threading.Thread):
    """单工作线程：从 cmd_q 取命令执行，结果 / 日志写入 out_q。

    命令是三元组 (tag, desc, fn)：
      * tag  —— 'cmd'（普通指令）/ 'connect' / 'disconnect' / 'poll' / 'quit'
      * desc —— 用于日志显示的人类可读描述
      * fn   —— fn(worker) -> result，可通过 worker.ctrl 访问控制器
    """

    def __init__(self, out_q: "queue.Queue"):
        super().__init__(daemon=True)
        self.cmd_q: "queue.Queue" = queue.Queue()
        self.out_q = out_q
        self.ctrl: SMC600Controller | None = None

    def submit(self, tag: str, desc: str, fn):
        self.cmd_q.put((tag, desc, fn))

    def run(self):
        while True:
            tag, desc, fn = self.cmd_q.get()
            if tag == "quit":
                self._safe_shutdown()
                return
            try:
                result = fn(self)
                self.out_q.put((tag, desc, True, result))
            except Exception as exc:  # 含 SmcError / SafetyError / 输入错误
                self.out_q.put((tag, desc, False, exc))

    def _safe_shutdown(self):
        c = self.ctrl
        if not c:
            return
        try:
            if c.connected and not c.dry_run:
                c.stop_all()
        except Exception:
            pass
        try:
            if c.connected:
                c.close()
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# 单轴面板
# --------------------------------------------------------------------------- #
class AxisPanel(ttk.LabelFrame):
    def __init__(self, parent, app: "App", axis: int):
        cfg = AXIS_CONFIG[axis]
        super().__init__(parent, text=f"轴 {axis} · {cfg['name']}")
        self.app = app
        self.axis = axis
        self.rel_zero = 0.0
        self.last_pos = 0.0

        self.abs_target = tk.DoubleVar(value=0.0)
        self.rel_dist = tk.DoubleVar(value=0.1)
        self.jog_step = tk.DoubleVar(value=0.05)
        self.set_pos = tk.DoubleVar(value=0.0)
        self.dir_var = tk.StringVar(value="正向")

        self.cur_pos = tk.StringVar(value="--")
        self.rel_pos = tk.StringVar(value="--")
        self.io_state = tk.StringVar(value="未连接")
        self._build()

    def _build(self):
        pad = dict(padx=3, pady=2)
        r = 0
        info = (f"当量 {AXIS_CONFIG[self.axis]['pulse_equiv']} pulse/unit"
                f" · 单次上限 {MAX_SINGLE_MOVE.get(self.axis)}")
        ttk.Label(self, text=info, foreground="#666").grid(
            row=r, column=0, columnspan=3, sticky="w", **pad)

        # ---- 实时位置 / 信号 ----
        r += 1
        disp = ttk.Frame(self)
        disp.grid(row=r, column=0, columnspan=3, sticky="ew", **pad)
        ttk.Label(disp, text="当前").grid(row=0, column=0, sticky="e", padx=2)
        ttk.Label(disp, textvariable=self.cur_pos, foreground="#06c",
                  font=("Consolas", 16, "bold"), width=11, anchor="w").grid(
            row=0, column=1, sticky="w")
        ttk.Label(disp, text="相对").grid(row=1, column=0, sticky="e", padx=2)
        ttk.Label(disp, textvariable=self.rel_pos, foreground="#444",
                  font=("Consolas", 11), width=11, anchor="w").grid(
            row=1, column=1, sticky="w")
        ttk.Label(disp, text="信号").grid(row=2, column=0, sticky="e", padx=2)
        self.io_label = ttk.Label(disp, textvariable=self.io_state)
        self.io_label.grid(row=2, column=1, sticky="w")

        r += 1
        ttk.Separator(self, orient="horizontal").grid(
            row=r, column=0, columnspan=3, sticky="ew", pady=4)

        # ---- 绝对 / 相对定位 ----
        r += 1
        ttk.Label(self, text="绝对目标:").grid(row=r, column=0, sticky="e", **pad)
        ttk.Entry(self, textvariable=self.abs_target, width=10).grid(row=r, column=1, **pad)
        ttk.Button(self, text="绝对定位", command=self.do_abs).grid(
            row=r, column=2, sticky="ew", **pad)

        r += 1
        ttk.Label(self, text="相对距离:").grid(row=r, column=0, sticky="e", **pad)
        ttk.Entry(self, textvariable=self.rel_dist, width=10).grid(row=r, column=1, **pad)
        ttk.Button(self, text="相对定位", command=self.do_rel).grid(
            row=r, column=2, sticky="ew", **pad)

        # ---- 点动（定步） ----
        r += 1
        ttk.Label(self, text="点动步距:").grid(row=r, column=0, sticky="e", **pad)
        ttk.Entry(self, textvariable=self.jog_step, width=10).grid(row=r, column=1, **pad)
        box = ttk.Frame(self)
        box.grid(row=r, column=2, sticky="ew", **pad)
        ttk.Button(box, text="步 -", width=5, command=lambda: self.do_step(-1)).pack(
            side="left", expand=True, fill="x")
        ttk.Button(box, text="步 +", width=5, command=lambda: self.do_step(+1)).pack(
            side="left", expand=True, fill="x")

        # ---- 点动（按住连续走、松开停） ----
        r += 1
        ttk.Label(self, text="按住点动:").grid(row=r, column=0, sticky="e", **pad)
        hold = ttk.Frame(self)
        hold.grid(row=r, column=1, columnspan=2, sticky="ew", **pad)
        bneg = ttk.Button(hold, text="◀ 按住 -")
        bpos = ttk.Button(hold, text="按住 + ▶")
        bneg.pack(side="left", expand=True, fill="x", padx=1)
        bpos.pack(side="left", expand=True, fill="x", padx=1)
        bneg.bind("<ButtonPress-1>", lambda e: self.do_jog_hold(-1))
        bneg.bind("<ButtonRelease-1>", lambda e: self.do_jog_stop())
        bpos.bind("<ButtonPress-1>", lambda e: self.do_jog_hold(+1))
        bpos.bind("<ButtonRelease-1>", lambda e: self.do_jog_stop())

        # ---- 定速运动 ----
        r += 1
        ttk.Label(self, text="定速方向:").grid(row=r, column=0, sticky="e", **pad)
        ttk.Combobox(self, textvariable=self.dir_var, values=["正向", "负向"],
                     state="readonly", width=8).grid(row=r, column=1, **pad)
        ttk.Button(self, text="定速运动", command=self.do_vmove).grid(
            row=r, column=2, sticky="ew", **pad)

        # ---- 停止 ----
        r += 1
        stop = ttk.Frame(self)
        stop.grid(row=r, column=0, columnspan=3, sticky="ew", **pad)
        ttk.Button(stop, text="减速停止", command=lambda: self.do_stop(False)).pack(
            side="left", expand=True, fill="x", padx=2)
        ttk.Button(stop, text="立即停止", command=lambda: self.do_stop(True)).pack(
            side="left", expand=True, fill="x", padx=2)

        # ---- 设坐标 / 相对清零 ----
        r += 1
        ttk.Label(self, text="设为坐标:").grid(row=r, column=0, sticky="e", **pad)
        ttk.Entry(self, textvariable=self.set_pos, width=10).grid(row=r, column=1, **pad)
        ttk.Button(self, text="设置当前位置", command=self.do_set_pos).grid(
            row=r, column=2, sticky="ew", **pad)

        r += 1
        ttk.Button(self, text="相对清零", command=self.do_rel_zero).grid(
            row=r, column=0, columnspan=3, sticky="ew", **pad)

        r += 1
        ttk.Separator(self, orient="horizontal").grid(
            row=r, column=0, columnspan=3, sticky="ew", pady=4)

        # ---- 回零 ----
        r += 1
        ttk.Button(self, text="回零（单独执行）", command=self.do_home).grid(
            row=r, column=0, columnspan=3, sticky="ew", **pad)

    # ---- 取输入（带异常友好提示） ----
    def _f(self, var: tk.DoubleVar, name: str):
        try:
            return float(var.get())
        except (tk.TclError, ValueError):
            raise ValueError(f"轴{self.axis} {name} 输入不是合法数字")

    # ---- 动作：都通过 app.submit 投递到工作线程 ----
    def do_abs(self):
        v = self._f(self.abs_target, "绝对目标")
        self.app.submit(f"轴{self.axis} 绝对定位 -> {v:g}",
                        lambda w: w.ctrl.move_absolute(self.axis, v, wait=False))

    def do_rel(self):
        v = self._f(self.rel_dist, "相对距离")
        self.app.submit(f"轴{self.axis} 相对定位 {v:+g}",
                        lambda w: w.ctrl.move_relative(self.axis, v, wait=False))

    def do_step(self, sign):
        step = abs(self._f(self.jog_step, "点动步距")) * sign
        self.app.submit(f"轴{self.axis} 点动 {step:+g}",
                        lambda w: w.ctrl.move_relative(self.axis, step, wait=False))

    def do_jog_hold(self, sign):
        self.app.submit(f"轴{self.axis} 按住点动 {'正' if sign > 0 else '负'}",
                        lambda w: w.ctrl.vmove(self.axis, sign), quiet=True)

    def do_jog_stop(self):
        self.app.submit(f"轴{self.axis} 松开停止",
                        lambda w: w.ctrl.stop_axis(self.axis, immediate=False), quiet=True)

    def do_vmove(self):
        d = 1 if self.dir_var.get() == "正向" else -1
        self.app.submit(f"轴{self.axis} 定速 {'正' if d > 0 else '负'}",
                        lambda w: w.ctrl.vmove(self.axis, d))

    def do_stop(self, immediate):
        self.app.submit(f"轴{self.axis} {'立即' if immediate else '减速'}停止",
                        lambda w: w.ctrl.stop_axis(self.axis, immediate=immediate))

    def do_set_pos(self):
        v = self._f(self.set_pos, "设为坐标")
        self.app.submit(f"轴{self.axis} 设坐标 = {v:g}",
                        lambda w: w.ctrl.set_position(self.axis, v))

    def do_rel_zero(self):
        # 相对清零只改界面里的参考零点，不动设备
        self.rel_zero = self.last_pos
        self.rel_pos.set(f"{0.0:.4f}")
        self.app.log(f"轴{self.axis} 相对清零（参考点 = {self.rel_zero:.4f}）")

    def do_home(self):
        if not messagebox.askokcancel("回零确认", f"确定让轴 {self.axis} 回零吗？设备将运动。"):
            return
        self.app.submit(f"轴{self.axis} 回零",
                        lambda w: w.ctrl.home(self.axis, wait=False))

    # ---- 由主线程在收到轮询快照时调用 ----
    def update_display(self, pos: float, io: dict):
        self.last_pos = pos
        self.cur_pos.set(f"{pos:.4f}")
        self.rel_pos.set(f"{pos - self.rel_zero:.4f}")
        active = [k for k, v in io.items() if v]
        bad = any(k in BAD_SIGNALS for k in active)
        self.io_state.set("正常" if not active else " ".join(active))
        self.io_label.config(foreground="red" if bad else "#080")

    def set_disconnected(self):
        self.cur_pos.set("--")
        self.rel_pos.set("--")
        self.io_state.set("未连接")
        self.io_label.config(foreground="#999")


# --------------------------------------------------------------------------- #
# 主窗口
# --------------------------------------------------------------------------- #
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("SMC600 控制界面")
        self.minsize(1180, 700)

        self.connected = False
        self.poll_pending = False

        self.card_no = tk.IntVar(value=0)
        self.link = tk.StringVar(value="ethernet")
        self.address = tk.StringVar(value="192.168.5.11")
        self.baud = tk.IntVar(value=115200)
        self.dry_run = tk.BooleanVar(value=False)
        self.status = tk.StringVar(value="未连接")

        self.out_q: "queue.Queue" = queue.Queue()
        self.worker = ControllerWorker(self.out_q)
        self.worker.start()

        self._build_style()
        self._build()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(DRAIN_MS, self._drain)
        self.after(POLL_MS, self._tick_poll)

    def _build_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Estop.TButton", foreground="white", background="#c0392b",
                        font=("", 11, "bold"))
        style.map("Estop.TButton", background=[("active", "#e74c3c")])

    def _build(self):
        # ---- 连接栏 ----
        top = ttk.LabelFrame(self, text="连接")
        top.pack(fill="x", padx=8, pady=6)
        ttk.Label(top, text="卡号").grid(row=0, column=0, padx=3, pady=6)
        ttk.Entry(top, textvariable=self.card_no, width=4).grid(row=0, column=1)
        ttk.Label(top, text="方式").grid(row=0, column=2, padx=3)
        ttk.Combobox(top, textvariable=self.link, values=["ethernet", "serial"],
                     state="readonly", width=9).grid(row=0, column=3)
        ttk.Label(top, text="地址/COM").grid(row=0, column=4, padx=3)
        ttk.Entry(top, textvariable=self.address, width=15).grid(row=0, column=5)
        ttk.Label(top, text="波特率").grid(row=0, column=6, padx=3)
        ttk.Entry(top, textvariable=self.baud, width=8).grid(row=0, column=7)
        self.chk_dry = ttk.Checkbutton(top, text="仿真(DRY_RUN)", variable=self.dry_run)
        self.chk_dry.grid(row=0, column=8, padx=8)
        self.btn_conn = ttk.Button(top, text="连接", command=self.connect)
        self.btn_conn.grid(row=0, column=9, padx=4)
        self.btn_disc = ttk.Button(top, text="断开", command=self.disconnect, state="disabled")
        self.btn_disc.grid(row=0, column=10, padx=4)
        self.btn_servo_on = ttk.Button(top, text="全轴使能", command=self.servo_on_all, state="disabled")
        self.btn_servo_on.grid(row=0, column=11, padx=4)
        self.btn_servo_off = ttk.Button(top, text="关闭使能", command=self.servo_off_all, state="disabled")
        self.btn_servo_off.grid(row=0, column=12, padx=4)
        ttk.Button(top, text="■ 全部停止 / 急停", style="Estop.TButton",
                   command=self.emg).grid(row=0, column=13, padx=12, ipady=2)

        # ---- 轴面板 ----
        body = ttk.Frame(self)
        body.pack(fill="x", padx=8, pady=4)
        self.panels = []
        for i, axis in enumerate(sorted(AXIS_CONFIG)):
            p = AxisPanel(body, self, axis)
            p.grid(row=0, column=i, padx=5, pady=4, sticky="n")
            body.columnconfigure(i, weight=1)
            self.panels.append(p)

        # ---- 日志面板 ----
        logf = ttk.LabelFrame(self, text="操作日志")
        logf.pack(fill="both", expand=True, padx=8, pady=4)
        self.logbox = scrolledtext.ScrolledText(logf, height=8, state="disabled",
                                                 font=("Consolas", 9), wrap="none")
        self.logbox.pack(fill="both", expand=True, padx=4, pady=4)
        self.logbox.tag_config("err", foreground="#c0392b")
        self.logbox.tag_config("ok", foreground="#080")

        # ---- 状态栏 ----
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=8, pady=(0, 6))
        ttk.Label(bar, textvariable=self.status, foreground="#06c").pack(anchor="w")

    # ------------------------------------------------------------------ #
    # 命令投递 / 日志
    # ------------------------------------------------------------------ #
    def submit(self, desc, fn, *, require_conn=True, quiet=False):
        """把一条控制命令投递给工作线程。"""
        if require_conn and not self.connected:
            messagebox.showwarning("未连接", "请先连接控制卡")
            return
        if not quiet:
            self.log(f"→ {desc}")
        self.worker.submit("cmd", desc, fn)

    def log(self, text: str, tag: str | None = None):
        ts = datetime.now().strftime("%H:%M:%S")
        self.logbox.config(state="normal")
        self.logbox.insert("end", f"[{ts}] {text}\n", tag or ())
        self.logbox.see("end")
        # 限制日志行数，避免长时间运行内存增长
        if int(self.logbox.index("end-1c").split(".")[0]) > 500:
            self.logbox.delete("1.0", "100.0")
        self.logbox.config(state="disabled")

    # ------------------------------------------------------------------ #
    # 连接 / 断开 / 急停
    # ------------------------------------------------------------------ #
    def connect(self):
        if self.connected:
            return
        try:
            card = int(self.card_no.get())
            baud = int(self.baud.get())
        except (tk.TclError, ValueError):
            messagebox.showerror("参数错误", "卡号 / 波特率必须是整数")
            return
        link = self.link.get()
        addr = self.address.get()
        dry = bool(self.dry_run.get())

        def fn(w):
            w.ctrl = SMC600Controller(
                card_no=card, link=link, address=addr,
                baudrate=baud, dry_run=dry,
            )
            w.ctrl.open()
            w.ctrl.configure_all_axes()
            return dry

        self.btn_conn.config(state="disabled")
        self.log(f"→ 连接控制卡（卡{card} {link} {addr}{'，仿真' if dry else ''}）")
        self.worker.submit("connect", "连接", fn)

    def disconnect(self):
        if not self.connected:
            return
        def fn(w):
            if w.ctrl:
                w.ctrl.close()
                w.ctrl = None
        self.log("→ 断开控制卡")
        self.worker.submit("disconnect", "断开", fn)

    def emg(self):
        # 急停始终允许投递（即便界面以为未连接）；工作线程命令短，能很快插队执行
        self.log("→ 全部停止 / 急停", "err")
        self.worker.submit("cmd", "全部停止 / 急停",
                           lambda w: w.ctrl.stop_all() if w.ctrl and w.ctrl.connected else None)

    def servo_on_all(self):
        self.submit(
            "全轴使能(SEVON=1)",
            lambda w: w.ctrl.set_all_sevon(True),
        )

    def servo_off_all(self):
        if not messagebox.askokcancel("关闭使能确认", "确定关闭全部轴伺服使能吗？电机可能失去保持力。"):
            return
        self.submit(
            "关闭全部轴使能(SEVON=0)",
            lambda w: w.ctrl.set_all_sevon(False),
        )

    # ------------------------------------------------------------------ #
    # 轮询
    # ------------------------------------------------------------------ #
    def _tick_poll(self):
        if self.connected and not self.poll_pending:
            self.poll_pending = True
            self.worker.submit("poll", "poll", self._poll_fn)
        self.after(POLL_MS, self._tick_poll)

    @staticmethod
    def _poll_fn(w):
        c = w.ctrl
        if not (c and c.connected):
            return None
        snap = {}
        for axis in AXIS_CONFIG:
            pos = c.get_position(axis)
            io = c.decode_io_status(c.read_io_status(axis))
            snap[axis] = (pos, io)
        return snap

    # ------------------------------------------------------------------ #
    # 主线程：排空工作线程回传，刷新界面
    # ------------------------------------------------------------------ #
    def _drain(self):
        try:
            while True:
                tag, desc, ok, payload = self.out_q.get_nowait()
                self._handle(tag, desc, ok, payload)
        except queue.Empty:
            pass
        self.after(DRAIN_MS, self._drain)

    def _handle(self, tag, desc, ok, payload):
        if tag == "poll":
            self.poll_pending = False
            if ok and payload is not None:
                for p in self.panels:
                    pos, io = payload[p.axis]
                    p.update_display(pos, io)
            return

        if tag == "connect":
            if ok:
                self.connected = True
                self.btn_conn.config(state="disabled")
                self.btn_disc.config(state="normal")
                self.btn_servo_on.config(state="normal")
                self.btn_servo_off.config(state="normal")
                self.chk_dry.config(state="disabled")
                msg = "已连接" + ("（仿真）" if payload else "")
                self.status.set(msg)
                self.log(msg, "ok")
            else:
                self.connected = False
                self.btn_conn.config(state="normal")
                self.status.set("连接失败")
                self.log(f"连接失败：{payload}", "err")
                messagebox.showerror("连接失败", str(payload))
            return

        if tag == "disconnect":
            self.connected = False
            self.btn_conn.config(state="normal")
            self.btn_disc.config(state="disabled")
            self.btn_servo_on.config(state="disabled")
            self.btn_servo_off.config(state="disabled")
            self.chk_dry.config(state="normal")
            for p in self.panels:
                p.set_disconnected()
            self.status.set("已断开")
            self.log("已断开", "ok" if ok else "err")
            return

        # 普通命令结果
        if ok:
            self.status.set(desc + " 成功")
            detail = ""
            if isinstance(payload, dict):
                detail = "：" + " ".join(f"轴{k}={v}" for k, v in sorted(payload.items()))
            self.log(f"✓ {desc}{detail}", "ok")
        else:
            self.status.set(desc + " 失败")
            self.log(f"✗ {desc}：{payload}", "err")
            # 安全 / 运动错误弹窗提醒；输入错误也提示
            messagebox.showerror("运动控制错误", f"{desc} 失败\n{payload}")

    # ------------------------------------------------------------------ #
    def on_close(self):
        try:
            self.worker.submit("quit", "退出", lambda w: None)
        finally:
            self.after(200, self.destroy)


if __name__ == "__main__":
    App().mainloop()
