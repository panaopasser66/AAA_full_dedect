"""SMC600 系列运动控制卡的 Python 封装（基于 LTSMC.dll，ctypes）。

设计要点
--------
1. 底层封装：用 ctypes.WinDLL 加载 LTSMC.dll，所有函数显式设置 argtypes / restype，
   每次调用后检查返回值，出错抛 SmcError 并打印函数名、参数、返回码。
2. 统一单位：初始化时对每轴调用一次 smc_set_equiv 设置脉冲当量，之后所有移动 / 读位 /
   速度参数全部使用「用户单位」（mm 或 degree）。业务层不出现任何手动乘脉冲当量的写法。
   （如确需脉冲，唯一入口是 unit_to_pulse()。）
3. 安全限制：轴号校验、单次最大移动量校验、移动前后限位/报警检查、移动后记录位置、
   超时自动 stop_axis；回零必须单独调用，绝不自动执行。
4. 日志：每次移动写一行 CSV。

参考：coding_API.pdf（雷赛 API V2.1）、SMC600 系列用户手册 V2.2。
"""
from __future__ import annotations

import os
import csv
import time
import ctypes
from datetime import datetime
from pathlib import Path
from ctypes import c_short, c_ushort, c_double, c_char_p, c_ulong, c_long, POINTER, byref


# --------------------------------------------------------------------------- #
# 轴参数配置（控制卡轴编号 0/1/2/3，界面第四轴 = 代码 axis=3）
# --------------------------------------------------------------------------- #
AXIS_CONFIG = {
    0: {
        "name": "axis0",
        "pulse_equiv": 1000,
        "start_vel": 0,
        "move_vel": 50,
        "stop_vel": 10,
        "acc_time": 0.1,
        "dec_time": 0.1,
        "s_time": 0,
        "home_mode": "一次回零",
        "home_dir": 1,
    },
    1: {
        "name": "axis1",
        "pulse_equiv": 10000,
        "start_vel": 0,
        "move_vel": 10,
        "stop_vel": 10,
        "acc_time": 0.2,
        "dec_time": 0.2,
        "s_time": 0.1,
        "home_mode": "一次回零+反找",
        "home_dir": -1,
    },
    2: {
        "name": "axis2",
        "pulse_equiv": 50000,
        "start_vel": 0,
        "move_vel": 10,
        "stop_vel": 10,
        "acc_time": 0.2,
        "dec_time": 0.2,
        "s_time": 0.5,
        "home_mode": "两次回零",
        "home_dir": -1,
    },
    3: {
        "name": "axis3_or_4th_axis",
        "pulse_equiv": 25000,
        "start_vel": 0,
        "move_vel": 10,
        "stop_vel": 10,
        "acc_time": 0.2,
        "dec_time": 0.2,
        "s_time": 0,
        "home_mode": "两次回零",
        "home_dir": -1,
    },
}

# 单次最大移动量（用户单位）。默认禁止大距离移动；如需更大需显式调整。
# 既要支持 0.05 / 0.1 这种小步实验，又要拦住误输入的大数。
MAX_SINGLE_MOVE = {0: 5.0, 1: 5.0, 2: 5.0, 3: 5.0}
DEFAULT_MAX_SINGLE_MOVE = 5.0

# 脉冲输出模式：脉冲+方向（手册表 4-1，模式 0~3 均为脉冲+方向，取默认 0）
PULSE_OUTMODE_PULSE_DIR = 0

# 连接方式（smc_board_init 的 type 参数）
LINK_SERIAL = 1
LINK_ETHERNET = 2

# smc_pmove_unit 的 posi_mode（手册：0=相对，1=绝对）
POSI_RELATIVE = 0
POSI_ABSOLUTE = 1

# smc_stop 的 stop_mode（手册：0=减速停止，1=立即停止）
STOP_DECEL = 0
STOP_IMMEDIATE = 1

# 回零模式映射（SMC600：0 一次回零 / 1 一次回零+反找 / 2 二次回零）
HOME_MODE_MAP = {
    "一次回零": 0,
    "一次回零+反找": 1,
    "两次回零": 2,
}

# smc_axis_io_status 返回值的位定义
IO_BIT_ALM = 1 << 0   # 伺服报警
IO_BIT_ELP = 1 << 1   # 正硬限位 +EL
IO_BIT_ELN = 1 << 2   # 负硬限位 -EL
IO_BIT_EMG = 1 << 3   # 急停
IO_BIT_ORG = 1 << 4   # 原点
IO_BIT_SLP = 1 << 6   # 正软限位
IO_BIT_SLN = 1 << 7   # 负软限位

DLL_NAME = "LTSMC.dll"
DEFAULT_LOG_FILE = Path(__file__).with_name("smc600_move_log.csv")
LOG_FIELDS = [
    "time",
    "axis",
    "command_type",
    "target_or_delta",
    "pulse_equiv",
    "before_position",
    "after_position",
    "return_code",
    "duration_s",
    "success",
    "error_message",
]


class SmcError(RuntimeError):
    """DLL 调用失败或安全检查不通过时抛出。"""


class SafetyError(SmcError):
    """安全限制（轴号 / 移动量 / 限位报警）不通过。"""


def unit_to_pulse(axis: int, value: float) -> int:
    """用户单位 -> 脉冲。仅在确需脉冲接口时使用，是唯一的换算入口。

    本封装统一走 unit 接口，正常业务路径不会调用本函数。
    """
    return round(value * AXIS_CONFIG[axis]["pulse_equiv"])


class SMC600Controller:
    """SMC600 控制卡高层接口。"""

    def __init__(
        self,
        card_no: int = 0,
        link: str = "ethernet",
        address: str = "192.168.5.11",
        baudrate: int = 115200,
        dll_name: str = DLL_NAME,
        log_file: str | Path = DEFAULT_LOG_FILE,
        dry_run: bool = False,
        poll_interval_s: float = 0.05,
    ):
        self.card_no = card_no
        self.link = link.lower()
        self.address = address
        self.baudrate = baudrate
        self.dll_name = dll_name
        self.log_file = Path(log_file)
        self.dry_run = dry_run
        self.poll_interval_s = poll_interval_s
        self.connected = False

        self.dll = self._load_dll(dll_name) if not dry_run else None
        if not dry_run:
            self._setup_prototypes()
        self._ensure_log_header()

    @staticmethod
    def _load_dll(dll_name: str):
        """用绝对路径加载 DLL，并把其所在目录加入依赖搜索路径。

        LTSMC.dll 依赖同目录下的 bspline_dll.dll 等文件，os.add_dll_directory
        能保证这些依赖被找到（Python 3.8+）。
        """
        path = Path(dll_name)
        if not path.is_absolute():
            path = Path(__file__).resolve().parent / dll_name
        if not path.exists():
            raise SmcError(f"找不到 DLL：{path}")
        try:
            if hasattr(os, "add_dll_directory"):
                os.add_dll_directory(str(path.parent))
            return ctypes.WinDLL(str(path))
        except OSError as exc:
            raise SmcError(
                f"加载 {path} 失败：{exc}\n"
                "常见原因：1) 缺少依赖 DLL（如 bspline_dll.dll，需与 LTSMC.dll 同目录）；"
                "2) Python 位数与 DLL 不一致（本 DLL 为 64 位，需 64 位 Python）；"
                "3) 未安装控制卡驱动。"
            ) from exc

    # ------------------------------------------------------------------ #
    # ctypes 原型：所有函数显式 argtypes / restype
    # ------------------------------------------------------------------ #
    def _setup_prototypes(self):
        d = self.dll
        d.smc_board_init.argtypes = [c_ushort, c_ushort, c_char_p, c_ulong]
        d.smc_board_init.restype = c_short
        d.smc_board_close.argtypes = [c_ushort]
        d.smc_board_close.restype = c_short

        d.smc_set_pulse_outmode.argtypes = [c_ushort, c_ushort, c_ushort]
        d.smc_set_pulse_outmode.restype = c_short
        d.smc_set_equiv.argtypes = [c_ushort, c_ushort, c_double]
        d.smc_set_equiv.restype = c_short
        d.smc_set_profile_unit.argtypes = [
            c_ushort, c_ushort, c_double, c_double, c_double, c_double, c_double,
        ]
        d.smc_set_profile_unit.restype = c_short
        d.smc_set_s_profile.argtypes = [c_ushort, c_ushort, c_ushort, c_double]
        d.smc_set_s_profile.restype = c_short

        # 注意：posi_mode 是 WORD（0 相对 / 1 绝对）
        d.smc_pmove_unit.argtypes = [c_ushort, c_ushort, c_double, c_ushort]
        d.smc_pmove_unit.restype = c_short
        # 定速（连续）运动：dir 0=负向 1=正向
        d.smc_vmove.argtypes = [c_ushort, c_ushort, c_ushort]
        d.smc_vmove.restype = c_short
        # 注意：stop_mode 是 WORD（0 减速 / 1 立即），不是 double
        d.smc_stop.argtypes = [c_ushort, c_ushort, c_ushort]
        d.smc_stop.restype = c_short
        d.smc_emg_stop.argtypes = [c_ushort]
        d.smc_emg_stop.restype = c_short

        d.smc_check_done.argtypes = [c_ushort, c_ushort]
        d.smc_check_done.restype = c_short
        d.smc_get_position_unit.argtypes = [c_ushort, c_ushort, POINTER(c_double)]
        d.smc_get_position_unit.restype = c_short
        d.smc_set_position_unit.argtypes = [c_ushort, c_ushort, c_double]
        d.smc_set_position_unit.restype = c_short
        d.smc_axis_io_status.argtypes = [c_ushort, c_ushort]
        d.smc_axis_io_status.restype = c_short
        d.smc_get_stop_reason.argtypes = [c_ushort, c_ushort, POINTER(c_long)]
        d.smc_get_stop_reason.restype = c_short
        d.smc_write_sevon_pin.argtypes = [c_ushort, c_ushort, c_ushort]
        d.smc_write_sevon_pin.restype = c_short
        d.smc_read_sevon_pin.argtypes = [c_ushort, c_ushort]
        d.smc_read_sevon_pin.restype = c_short

        d.smc_set_homemode.argtypes = [c_ushort, c_ushort, c_ushort, c_double, c_ushort, c_ushort]
        d.smc_set_homemode.restype = c_short
        d.smc_set_home_profile_unit.argtypes = [
            c_ushort, c_ushort, c_double, c_double, c_double, c_double,
        ]
        d.smc_set_home_profile_unit.restype = c_short
        d.smc_home_move.argtypes = [c_ushort, c_ushort]
        d.smc_home_move.restype = c_short
        d.smc_get_home_result.argtypes = [c_ushort, c_ushort, POINTER(c_ushort)]
        d.smc_get_home_result.restype = c_short

    # ------------------------------------------------------------------ #
    # DLL 调用与返回值检查
    # ------------------------------------------------------------------ #
    def _call(self, name: str, *cargs) -> int:
        """调用一个「返回错误码」型 DLL 函数：0 成功，非 0 抛异常。

        dry_run 模式下只打印不执行，返回 0。
        """
        printable = ", ".join(self._fmt_arg(a) for a in cargs)
        if self.dry_run:
            print(f"[DRY_RUN] {name}({printable})")
            return 0
        func = getattr(self.dll, name)
        ret = func(*cargs)
        if ret != 0:
            raise SmcError(f"{name}({printable}) 返回错误码 {ret}")
        return ret

    @staticmethod
    def _fmt_arg(a) -> str:
        if isinstance(a, bytes):
            return repr(a.decode("ascii", "replace"))
        try:
            return str(a.value)  # ctypes 标量
        except AttributeError:
            return str(a)

    def _ensure_connected(self):
        if not self.connected:
            raise SmcError("控制卡未连接，请先调用 open()")

    @staticmethod
    def validate_axis(axis: int):
        if axis not in AXIS_CONFIG:
            raise SafetyError(f"非法轴号 {axis!r}，仅允许 {sorted(AXIS_CONFIG)}")

    # ------------------------------------------------------------------ #
    # 连接 / 断开
    # ------------------------------------------------------------------ #
    def open(self):
        if self.connected:
            return
        link_type = LINK_ETHERNET if self.link == "ethernet" else LINK_SERIAL
        baud = 0 if link_type == LINK_ETHERNET else self.baudrate
        addr = self.address.encode("ascii")
        self._call(
            "smc_board_init",
            c_ushort(self.card_no), c_ushort(link_type), addr, c_ulong(baud),
        )
        self.connected = True
        print(f"[open] 控制卡 {self.card_no} 已连接（{self.link} {self.address}）")

    def close(self):
        if not self.connected:
            return
        try:
            self._call("smc_board_close", c_ushort(self.card_no))
        finally:
            self.connected = False
        print(f"[close] 控制卡 {self.card_no} 已关闭")

    # ------------------------------------------------------------------ #
    # 轴配置（脉冲当量在此处「设置一次」，之后全程用户单位）
    # ------------------------------------------------------------------ #
    def configure_all_axes(self):
        for axis in sorted(AXIS_CONFIG):
            self.configure_axis(axis)

    def configure_axis(self, axis: int):
        self.validate_axis(axis)
        self._ensure_connected()
        cfg = AXIS_CONFIG[axis]
        card = c_ushort(self.card_no)
        ax = c_ushort(axis)

        # 1) 脉冲输出模式：脉冲+方向
        self._call("smc_set_pulse_outmode", card, ax, c_ushort(PULSE_OUTMODE_PULSE_DIR))
        # 2) 脉冲当量（pulse/unit）—— 整个程序唯一一次设置当量的地方
        self._call("smc_set_equiv", card, ax, c_double(float(cfg["pulse_equiv"])))
        # 3) 速度曲线（时间模式，单位 unit/s 与 s）
        self._call(
            "smc_set_profile_unit", card, ax,
            c_double(float(cfg["start_vel"])),
            c_double(float(cfg["move_vel"])),
            c_double(float(cfg["acc_time"])),
            c_double(float(cfg["dec_time"])),
            c_double(float(cfg["stop_vel"])),
        )
        # 4) S 段时间（0~1 s）
        self._call("smc_set_s_profile", card, ax, c_ushort(0), c_double(float(cfg["s_time"])))
        print(f"[configure] {cfg['name']} (axis={axis}) 配置完成，pulse_equiv={cfg['pulse_equiv']}")

    # ------------------------------------------------------------------ #
    # 位置读取 / 清零
    # ------------------------------------------------------------------ #
    def get_position(self, axis: int) -> float:
        """返回当前指令位置（用户单位）。"""
        self.validate_axis(axis)
        self._ensure_connected()
        if self.dry_run:
            print(f"[DRY_RUN] smc_get_position_unit({self.card_no}, {axis}, &pos)")
            return 0.0
        pos = c_double(0.0)
        ret = self.dll.smc_get_position_unit(c_ushort(self.card_no), c_ushort(axis), byref(pos))
        if ret != 0:
            raise SmcError(f"smc_get_position_unit({self.card_no}, {axis}) 返回错误码 {ret}")
        return pos.value

    def set_position(self, axis: int, value: float):
        """将当前指令位置计数器设置为指定值（用户单位）。"""
        self.validate_axis(axis)
        self._ensure_connected()
        self._call("smc_set_position_unit", c_ushort(self.card_no), c_ushort(axis), c_double(float(value)))
        print(f"[set_pos] axis={axis} 当前位置已设为 {value:g}")

    def set_position_zero(self, axis: int):
        """将当前指令位置计数器清零（用户单位）。"""
        self.set_position(axis, 0.0)

    # ------------------------------------------------------------------ #
    # 伺服使能输出（SEVON / SRVON）
    # ------------------------------------------------------------------ #
    def write_sevon_pin(self, axis: int, on: bool):
        """设置指定轴伺服使能端口电平。on=True 输出高电平，False 输出低电平。"""
        self.validate_axis(axis)
        self._ensure_connected()
        level = 1 if on else 0
        self._call(
            "smc_write_sevon_pin",
            c_ushort(self.card_no), c_ushort(axis), c_ushort(level),
        )
        print(f"[sevon] axis={axis} 输出电平={level}")

    def read_sevon_pin(self, axis: int) -> int:
        """读取指定轴伺服使能端口电平，返回 0/1。"""
        self.validate_axis(axis)
        self._ensure_connected()
        if self.dry_run:
            print(f"[DRY_RUN] smc_read_sevon_pin({self.card_no}, {axis})")
            return 0
        return int(self.dll.smc_read_sevon_pin(c_ushort(self.card_no), c_ushort(axis)))

    def set_all_sevon(self, on: bool = True) -> dict[int, int]:
        """批量设置所有已配置轴的伺服使能输出，并返回各轴读回电平。"""
        levels = {}
        for axis in sorted(AXIS_CONFIG):
            self.write_sevon_pin(axis, on)
            levels[axis] = (1 if on else 0) if self.dry_run else self.read_sevon_pin(axis)
        return levels

    # ------------------------------------------------------------------ #
    # 限位 / 报警状态
    # ------------------------------------------------------------------ #
    def read_io_status(self, axis: int) -> int:
        """返回 smc_axis_io_status 的原始位掩码（dry_run 下返回 0）。"""
        self.validate_axis(axis)
        self._ensure_connected()
        if self.dry_run:
            print(f"[DRY_RUN] smc_axis_io_status({self.card_no}, {axis})")
            return 0
        return int(self.dll.smc_axis_io_status(c_ushort(self.card_no), c_ushort(axis)))

    def decode_io_status(self, status: int) -> dict:
        return {
            "ALM": bool(status & IO_BIT_ALM),
            "EL+": bool(status & IO_BIT_ELP),
            "EL-": bool(status & IO_BIT_ELN),
            "EMG": bool(status & IO_BIT_EMG),
            "ORG": bool(status & IO_BIT_ORG),
            "SL+": bool(status & IO_BIT_SLP),
            "SL-": bool(status & IO_BIT_SLN),
        }

    def check_safety_signals(self, axis: int, where: str):
        """移动前后检查报警/急停/限位，发现异常立即抛 SafetyError。"""
        status = self.read_io_status(axis)
        flags = self.decode_io_status(status)
        bad = [k for k in ("ALM", "EL+", "EL-", "EMG") if flags[k]]
        if bad:
            raise SafetyError(
                f"axis={axis} {where} 检测到异常信号 {bad}（io_status=0x{status & 0xFFFF:04X}）"
            )

    # ------------------------------------------------------------------ #
    # 运动
    # ------------------------------------------------------------------ #
    def _max_move(self, axis: int) -> float:
        return MAX_SINGLE_MOVE.get(axis, DEFAULT_MAX_SINGLE_MOVE)

    def move_relative(self, axis: int, distance: float, wait: bool = True):
        """相对移动（用户单位）。"""
        self._do_move(axis, distance, POSI_RELATIVE, "relative", wait)

    def move_absolute(self, axis: int, position: float, wait: bool = True):
        """绝对移动（用户单位）。"""
        self._do_move(axis, position, POSI_ABSOLUTE, "absolute", wait)

    def _do_move(self, axis: int, value: float, posi_mode: int, cmd: str, wait: bool):
        # ---- 安全检查 ----
        self.validate_axis(axis)
        self._ensure_connected()
        value = float(value)
        before = self.get_position(axis)

        # 单次移动量校验（绝对模式按相对位移计算）
        delta = value if posi_mode == POSI_RELATIVE else (value - before)
        limit = self._max_move(axis)
        if abs(delta) > limit:
            raise SafetyError(
                f"axis={axis} {cmd} 位移 {delta:g} 超过单次最大移动量 {limit:g}（用户单位）。"
                f"如确需大行程，请显式调整 MAX_SINGLE_MOVE。"
            )

        # 移动前限位/报警检查
        self.check_safety_signals(axis, "移动前")

        cfg = AXIS_CONFIG[axis]
        t0 = time.perf_counter()
        ret_code = 0
        success = False
        err_msg = ""
        after = before
        try:
            ret_code = self._call(
                "smc_pmove_unit",
                c_ushort(self.card_no), c_ushort(axis),
                c_double(value), c_ushort(posi_mode),
            )
            if wait:
                self.wait_done(axis)
            after = self.get_position(axis)
            # 移动后再次检查信号
            self.check_safety_signals(axis, "移动后")
            success = True
        except SmcError as exc:
            err_msg = str(exc)
            raise
        finally:
            duration = time.perf_counter() - t0
            self._log_move(
                axis=axis, command_type=cmd, target_or_delta=value,
                pulse_equiv=cfg["pulse_equiv"], before=before, after=after,
                return_code=ret_code, duration=duration, success=success, error=err_msg,
            )
            print(
                f"[{cmd}] axis={axis} target/delta={value:g} "
                f"before={before:.4f} after={after:.4f} "
                f"{'OK' if success else 'FAIL'}{' ' + err_msg if err_msg else ''}"
            )

    def wait_done(self, axis: int, timeout_s: float = 30):
        """轮询等待轴停止；超时则立即停止并抛异常。"""
        self.validate_axis(axis)
        self._ensure_connected()
        if self.dry_run:
            print(f"[DRY_RUN] wait_done(axis={axis}) -> 立即视为完成")
            return
        deadline = time.perf_counter() + timeout_s
        while True:
            done = int(self.dll.smc_check_done(c_ushort(self.card_no), c_ushort(axis)))
            if done == 1:
                return
            if time.perf_counter() > deadline:
                # 超时未停 -> 立即停止保护
                try:
                    self.stop_axis(axis, immediate=True)
                finally:
                    raise SmcError(f"axis={axis} 等待运动完成超时（{timeout_s}s），已执行立即停止")
            time.sleep(self.poll_interval_s)

    def stop_axis(self, axis: int, immediate: bool = True):
        """停止单轴。immediate=True 立即停止，False 减速停止。"""
        self.validate_axis(axis)
        self._ensure_connected()
        mode = STOP_IMMEDIATE if immediate else STOP_DECEL
        self._call("smc_stop", c_ushort(self.card_no), c_ushort(axis), c_ushort(mode))
        print(f"[stop] axis={axis} ({'立即' if immediate else '减速'}停止)")

    def stop_all(self):
        """急停所有轴。"""
        self._ensure_connected()
        self._call("smc_emg_stop", c_ushort(self.card_no))
        print("[stop_all] 所有轴急停")

    def vmove(self, axis: int, direction: int):
        """定速（连续）运动，用于点动/手动。direction>0 正向，否则负向。

        持续运动直到调用 stop_axis/stop_all。启动前检查报警/限位。
        """
        self.validate_axis(axis)
        self._ensure_connected()
        self.check_safety_signals(axis, "定速前")
        dir_word = 1 if direction > 0 else 0
        self._call("smc_vmove", c_ushort(self.card_no), c_ushort(axis), c_ushort(dir_word))
        print(f"[vmove] axis={axis} 定速运动 dir={'正' if dir_word else '负'}")

    # ------------------------------------------------------------------ #
    # 回零（必须单独调用，绝不在配置/初始化里自动执行）
    # ------------------------------------------------------------------ #
    def home(self, axis: int, wait: bool = True, timeout_s: float = 60,
             low_vel: float | None = None, high_vel: float | None = None):
        """回零运动。仅在被显式调用时执行，避免设备误动作。"""
        self.validate_axis(axis)
        self._ensure_connected()
        cfg = AXIS_CONFIG[axis]
        mode = HOME_MODE_MAP[cfg["home_mode"]]
        home_dir = 1 if cfg["home_dir"] > 0 else 0  # API: 1=正向, 0=负向
        card = c_ushort(self.card_no)
        ax = c_ushort(axis)

        low = cfg["start_vel"] if low_vel is None else low_vel
        high = cfg["move_vel"] if high_vel is None else high_vel

        self.check_safety_signals(axis, "回零前")
        self._call("smc_set_homemode", card, ax, c_ushort(home_dir),
                   c_double(1.0), c_ushort(mode), c_ushort(0))
        self._call("smc_set_home_profile_unit", card, ax,
                   c_double(float(low)), c_double(float(high)),
                   c_double(float(cfg["acc_time"])), c_double(0.0))
        self._call("smc_home_move", card, ax)
        print(f"[home] axis={axis} 启动回零（mode={cfg['home_mode']}, dir={cfg['home_dir']}）")
        if wait:
            self.wait_home_done(axis, timeout_s)

    def wait_home_done(self, axis: int, timeout_s: float = 60):
        if self.dry_run:
            print(f"[DRY_RUN] wait_home_done(axis={axis}) -> 立即视为完成")
            return
        deadline = time.perf_counter() + timeout_s
        state = c_ushort(0)
        while True:
            ret = self.dll.smc_get_home_result(c_ushort(self.card_no), c_ushort(axis), byref(state))
            if ret != 0:
                raise SmcError(f"smc_get_home_result(axis={axis}) 返回错误码 {ret}")
            if state.value == 1:
                print(f"[home] axis={axis} 回零完成")
                return
            if time.perf_counter() > deadline:
                try:
                    self.stop_axis(axis, immediate=True)
                finally:
                    raise SmcError(f"axis={axis} 回零超时（{timeout_s}s），已立即停止")
            time.sleep(self.poll_interval_s)

    # ------------------------------------------------------------------ #
    # 日志
    # ------------------------------------------------------------------ #
    def _ensure_log_header(self):
        if not self.log_file.exists():
            with self.log_file.open("w", newline="", encoding="utf-8-sig") as f:
                csv.writer(f).writerow(LOG_FIELDS)

    def _log_move(self, axis, command_type, target_or_delta, pulse_equiv,
                  before, after, return_code, duration, success, error):
        row = {
            "time": datetime.now().isoformat(timespec="milliseconds"),
            "axis": axis,
            "command_type": command_type,
            "target_or_delta": target_or_delta,
            "pulse_equiv": pulse_equiv,
            "before_position": round(before, 6),
            "after_position": round(after, 6),
            "return_code": return_code,
            "duration_s": round(duration, 4),
            "success": success,
            "error_message": error,
        }
        with self.log_file.open("a", newline="", encoding="utf-8-sig") as f:
            csv.DictWriter(f, fieldnames=LOG_FIELDS).writerow(row)

    # ------------------------------------------------------------------ #
    # 上下文管理
    # ------------------------------------------------------------------ #
    def __enter__(self):
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if self.connected and not self.dry_run:
                self.stop_all()
        finally:
            self.close()
