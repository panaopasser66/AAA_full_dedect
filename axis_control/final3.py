from __future__ import annotations

import sys
import ctypes
import configparser
from dataclasses import dataclass
from pathlib import Path
from ctypes import (
    c_short,
    c_ushort,
    c_double,
    c_char_p,
    c_ulong,
    POINTER,
    byref,
)
import tkinter as tk
from tkinter import ttk, messagebox


UNIT_CONVERT = {
    ("mm", "um"): 1000.0,
    ("um", "mm"): 1.0 / 1000.0,
    ("deg", "arcsec"): 3600.0,
    ("arcsec", "deg"): 1.0 / 3600.0,
}

UNIT_LABELS = {
    "mm": "mm",
    "um": "μm",
    "deg": "°",
    "arcsec": "″",
    "pulse": "脉冲",
}
UNIT_OPTIONS = list(UNIT_LABELS.keys())
CONFIG_FILE = Path(__file__).with_name("final_config.ini")


@dataclass
class AxisDefaults:
    unit: str = "mm"
    pulse_mode: int = 0
    equiv: float = 100.0
    min_speed: float = 0.0
    max_speed: float = 100.0
    stop_speed: float = 0.0
    acc: float = 0.1
    dec: float = 0.1
    s_curve: float = 0.0
    jog_step: float = 1.0


@dataclass
class AppConfig:
    axis_defaults: list[AxisDefaults]
    card_no: int = 0
    link_type: str = "Ethernet"
    ip_addr: str = "192.168.5.11"
    com_port: str = "COM1"
    baudrate: int = 115200
    poll_interval_ms: int = 200


class SmcError(RuntimeError):
    pass


def _find_motion_ini() -> Path | None:
    base_dir = Path(__file__).resolve().parent
    for folder in base_dir.glob("SMCIDE_*"):
        ini = folder / "config" / "motioncontroller.ini"
        if ini.exists():
            return ini
    return None


def _safe_getfloat(section: configparser.SectionProxy, key: str, default: float) -> float:
    try:
        return section.getfloat(key, fallback=default)
    except ValueError:
        return default


def _safe_getint(section: configparser.SectionProxy, key: str, default: int) -> int:
    try:
        return section.getint(key, fallback=default)
    except ValueError:
        return default


def load_axis_defaults(
    axis_count: int = 4, parser: configparser.ConfigParser | None = None
) -> list[AxisDefaults]:
    defaults = [AxisDefaults() for _ in range(axis_count)]
    if parser:
        for idx, default in enumerate(defaults):
            name = f"axis{idx}"
            if not parser.has_section(name):
                continue
            section = parser[name]
            default.unit = section.get("unit", default.unit)
            default.pulse_mode = _safe_getint(section, "pulse_mode", default.pulse_mode)
            default.equiv = _safe_getfloat(section, "equiv", default.equiv)
            default.min_speed = _safe_getfloat(section, "min_speed", default.min_speed)
            default.max_speed = _safe_getfloat(section, "max_speed", default.max_speed)
            default.stop_speed = _safe_getfloat(section, "stop_speed", default.stop_speed)
            default.acc = _safe_getfloat(section, "acc", default.acc)
            default.dec = _safe_getfloat(section, "dec", default.dec)
            default.s_curve = _safe_getfloat(section, "s_curve", default.s_curve)
            default.jog_step = _safe_getfloat(section, "jog_step", default.jog_step)
        return defaults
    if axis_count >= 1:
        defaults[0].unit = "deg"
        defaults[0].equiv = 1000.0
    ini_path = _find_motion_ini()
    if ini_path:
        parser = configparser.ConfigParser()
        parser.read(ini_path, encoding="utf-8")
        section = parser["AxisSet"] if parser.has_section("AxisSet") else None
        if section:
            for idx, default in enumerate(defaults, start=1):
                def _get(name: str, cast, fallback):
                    key = f"{name}{idx}"
                    try:
                        return cast(section.get(key, fallback=str(fallback)))
                    except Exception:
                        return fallback

                default.pulse_mode = _get("PULSET", int, default.pulse_mode)
                default.equiv = _get("EQUIV", float, default.equiv)
                default.min_speed = _get("STARTSPEED", float, default.min_speed)
                default.max_speed = _get("SPEED", float, default.max_speed)
                default.stop_speed = _get("ENDSPEED", float, default.stop_speed)
                default.acc = _get("ACC", float, default.acc)
                default.dec = _get("DEC", float, default.dec)
                default.s_curve = _get("SCURVE", float, default.s_curve)
    return defaults


def load_app_config(
    axis_count: int = 4, config_path: Path = CONFIG_FILE
) -> AppConfig:
    parser = configparser.ConfigParser()
    read_list = (
        parser.read(config_path, encoding="utf-8-sig") if config_path.exists() else []
    )
    has_local = bool(read_list)
    general = parser["general"] if parser.has_section("general") else None
    axis_total = (
        general.getint("axis_count", fallback=axis_count) if general else axis_count
    )
    poll_ms = general.getint("poll_interval_ms", fallback=200) if general else 200
    axis_defaults = load_axis_defaults(axis_total, parser if has_local else None)
    connection = parser["connection"] if parser.has_section("connection") else None
    card_no = connection.getint("card_no", fallback=0) if connection else 0
    link_type = connection.get("link_type", fallback="Ethernet") if connection else "Ethernet"
    ip_addr = connection.get("ip_addr", fallback="192.168.5.11") if connection else "192.168.5.11"
    com_port = connection.get("com_port", fallback="COM1") if connection else "COM1"
    baudrate = connection.getint("baudrate", fallback=115200) if connection else 115200
    return AppConfig(
        axis_defaults=axis_defaults,
        card_no=card_no,
        link_type=link_type,
        ip_addr=ip_addr,
        com_port=com_port,
        baudrate=baudrate,
        poll_interval_ms=poll_ms,
    )


class Smc600Api:
    def __init__(self, dll_name: str = "LTSMC.dll"):
        try:
            self.dll = ctypes.windll.LoadLibrary(dll_name)
        except Exception as exc:
            messagebox.showerror("DLL 加载失败", f"无法加载 {dll_name}\n{exc}")
            raise
        self._setup_prototypes()
        self.card_no: int | None = None
        self.connected = False

    def _setup_prototypes(self):
        dll = self.dll
        dll.smc_board_init.argtypes = [c_ushort, c_ushort, c_char_p, c_ulong]
        dll.smc_board_init.restype = c_short
        dll.smc_board_close.argtypes = [c_ushort]
        dll.smc_board_close.restype = c_short
        dll.smc_set_pulse_outmode.argtypes = [c_ushort, c_ushort, c_ushort]
        dll.smc_set_pulse_outmode.restype = c_short
        dll.smc_set_equiv.argtypes = [c_ushort, c_ushort, c_double]
        dll.smc_set_equiv.restype = c_short
        dll.smc_set_profile_unit.argtypes = [
            c_ushort,
            c_ushort,
            c_double,
            c_double,
            c_double,
            c_double,
            c_double,
        ]
        dll.smc_set_profile_unit.restype = c_short
        dll.smc_set_s_profile.argtypes = [c_ushort, c_ushort, c_ushort, c_double]
        dll.smc_set_s_profile.restype = c_short
        dll.smc_pmove_unit.argtypes = [c_ushort, c_ushort, c_double, c_ushort]
        dll.smc_pmove_unit.restype = c_short
        dll.smc_vmove.argtypes = [c_ushort, c_ushort, c_ushort]
        dll.smc_vmove.restype = c_short
        dll.smc_stop.argtypes = [c_ushort, c_ushort, c_double]
        dll.smc_stop.restype = c_short
        dll.smc_check_done.argtypes = [c_ushort, c_ushort]
        dll.smc_check_done.restype = c_short

        self._set_position_unit = getattr(dll, "smc_set_position_unit", None)
        if self._set_position_unit:
            self._set_position_unit.argtypes = [c_ushort, c_ushort, c_double]
            self._set_position_unit.restype = c_short
        self._get_position_unit = getattr(dll, "smc_get_position_unit", None)
        if self._get_position_unit:
            self._get_position_unit.argtypes = [
                c_ushort,
                c_ushort,
                POINTER(c_double),
            ]
            self._get_position_unit.restype = c_short
        self._get_position = getattr(dll, "smc_get_position", None)
        if self._get_position:
            self._get_position.argtypes = [
                c_ushort,
                c_ushort,
                POINTER(c_double),
            ]
            self._get_position.restype = c_short

    def _ensure(self):
        if not self.connected or self.card_no is None:
            raise SmcError("控制卡未连接")

    def _check(self, ret: int, name: str):
        if ret != 0:
            raise SmcError(f"{name} 返回错误码 {ret}")

    def connect(self, card_no: int, link: str, address: str, aux: int = 0):
        if self.connected:
            return
        link_type = 2 if link == "Ethernet" else 1
        try:
            addr_bytes = address.encode("ascii")
        except UnicodeEncodeError as exc:
            raise SmcError(f"地址仅支持 ASCII：{exc}") from exc
        ret = self.dll.smc_board_init(
            c_ushort(card_no), c_ushort(link_type), addr_bytes, c_ulong(aux)
        )
        self._check(ret, "smc_board_init")
        self.card_no = card_no
        self.connected = True

    def disconnect(self):
        if not self.connected or self.card_no is None:
            return
        ret = self.dll.smc_board_close(c_ushort(self.card_no))
        self._check(ret, "smc_board_close")
        self.connected = False
        self.card_no = None

    def set_pulse_mode(self, axis: int, mode: int):
        self._ensure()
        ret = self.dll.smc_set_pulse_outmode(
            c_ushort(self.card_no), c_ushort(axis), c_ushort(mode)
        )
        self._check(ret, "smc_set_pulse_outmode")

    def set_equiv(self, axis: int, equiv: float):
        self._ensure()
        ret = self.dll.smc_set_equiv(
            c_ushort(self.card_no), c_ushort(axis), c_double(equiv)
        )
        self._check(ret, "smc_set_equiv")

    def set_profile(
        self,
        axis: int,
        start_speed: float,
        run_speed: float,
        acc: float,
        dec: float,
        stop_speed: float,
        s_curve: float,
    ):
        self._ensure()
        ret = self.dll.smc_set_profile_unit(
            c_ushort(self.card_no),
            c_ushort(axis),
            c_double(start_speed),
            c_double(run_speed),
            c_double(acc),
            c_double(dec),
            c_double(stop_speed),
        )
        self._check(ret, "smc_set_profile_unit")
        ret = self.dll.smc_set_s_profile(
            c_ushort(self.card_no),
            c_ushort(axis),
            c_ushort(0),
            c_double(max(0.0, s_curve)),
        )
        self._check(ret, "smc_set_s_profile")

    def move_absolute(self, axis: int, target: float):
        self._ensure()
        ret = self.dll.smc_pmove_unit(
            c_ushort(self.card_no), c_ushort(axis), c_double(target), c_ushort(0)
        )
        self._check(ret, "smc_pmove_unit(abs)")

    def move_relative(self, axis: int, delta: float):
        self._ensure()
        ret = self.dll.smc_pmove_unit(
            c_ushort(self.card_no), c_ushort(axis), c_double(delta), c_ushort(1)
        )
        self._check(ret, "smc_pmove_unit(rel)")

    def vmove(self, axis: int, direction: int):
        self._ensure()
        ret = self.dll.smc_vmove(
            c_ushort(self.card_no), c_ushort(axis), c_ushort(direction)
        )
        self._check(ret, "smc_vmove")

    def stop(self, axis: int, dec_time: float):
        self._ensure()
        ret = self.dll.smc_stop(
            c_ushort(self.card_no), c_ushort(axis), c_double(dec_time)
        )
        self._check(ret, "smc_stop")

    def emergency_stop(self, axis: int):
        self.stop(axis, 0.0)

    def set_position(self, axis: int, value: float):
        if not self._set_position_unit:
            raise SmcError("当前 DLL 不支持 smc_set_position_unit")
        self._ensure()
        ret = self._set_position_unit(
            c_ushort(self.card_no), c_ushort(axis), c_double(value)
        )
        self._check(ret, "smc_set_position_unit")

    def get_position(self, axis: int, equiv: float) -> float:
        self._ensure()
        pos = c_double(0.0)
        if self._get_position_unit:
            ret = self._get_position_unit(
                c_ushort(self.card_no), c_ushort(axis), byref(pos)
            )
            if ret == 0:
                return pos.value
            raise SmcError(f"smc_get_position_unit 返回 {ret}")
        if self._get_position:
            ret = self._get_position(
                c_ushort(self.card_no), c_ushort(axis), byref(pos)
            )
            if ret == 0:
                scale = equiv if abs(equiv) > 1e-9 else 1.0
                return pos.value / scale
            raise SmcError(f"smc_get_position 返回 {ret}")
        raise SmcError("当前 DLL 未提供位置读取接口")


class AxisPanel(ttk.LabelFrame):
    HOLD_JOG_DELAY_MS = 350

    def __init__(self, parent, app: "App", axis_id: int, defaults: AxisDefaults):
        super().__init__(parent, text=f"轴 {axis_id}")
        self.app = app
        self.axis_id = axis_id
        self.rel_zero = 0.0
        self._unit_prev = defaults.unit

        self.unit_var = tk.StringVar(value=defaults.unit)
        self.pulse_mode = tk.IntVar(value=defaults.pulse_mode)
        self.equiv_var = tk.DoubleVar(value=defaults.equiv)
        self.min_speed = tk.DoubleVar(value=defaults.min_speed)
        self.max_speed = tk.DoubleVar(value=defaults.max_speed)
        self.stop_speed = tk.DoubleVar(value=defaults.stop_speed)
        self.acc = tk.DoubleVar(value=defaults.acc)
        self.dec = tk.DoubleVar(value=defaults.dec)
        self.s_curve = tk.DoubleVar(value=defaults.s_curve)
        self.abs_target = tk.DoubleVar(value=0.0)
        self.rel_target = tk.DoubleVar(value=0.0)
        self.jog_step = tk.DoubleVar(value=defaults.jog_step)
        self.set_pos_value = tk.DoubleVar(value=0.0)
        self.current_pos = tk.DoubleVar(value=0.0)
        self.relative_pos = tk.DoubleVar(value=0.0)
        self.dir_var = tk.StringVar(value="positive")
        self._jogging = False
        self._jog_direction = 0

        self._build_widgets()
        self.unit_var.trace_add("write", lambda *_: self._on_unit_change())

    def _build_widgets(self):
        pad = {"padx": 4, "pady": 2, "sticky": "ew"}
        frm_cmd = ttk.LabelFrame(self, text="单轴测试")
        frm_cmd.grid(row=0, column=0, padx=6, pady=4, sticky="nsew")
        frm_cmd.columnconfigure(1, weight=1)

        self._lbl_abs_target = ttk.Label(frm_cmd, text="")
        self._lbl_abs_target.grid(row=0, column=0, **pad)
        ttk.Entry(frm_cmd, textvariable=self.abs_target, width=12).grid(
            row=0, column=1, **pad
        )
        ttk.Button(frm_cmd, text="绝对定位", command=self.abs_move).grid(
            row=0, column=2, padx=4, pady=2
        )

        self._lbl_rel_target = ttk.Label(frm_cmd, text="")
        self._lbl_rel_target.grid(row=1, column=0, **pad)
        ttk.Entry(frm_cmd, textvariable=self.rel_target, width=12).grid(
            row=1, column=1, **pad
        )
        ttk.Button(frm_cmd, text="相对定位", command=self.rel_move).grid(
            row=1, column=2, padx=4, pady=2
        )

        self._lbl_step = ttk.Label(frm_cmd, text="")
        self._lbl_step.grid(row=2, column=0, **pad)
        ttk.Entry(frm_cmd, textvariable=self.jog_step, width=12).grid(
            row=2, column=1, **pad
        )
        btn_minus = tk.Button(frm_cmd, text="-", width=4)
        btn_plus = tk.Button(frm_cmd, text="+", width=4)
        self._bind_jog_button(btn_minus, -1)
        self._bind_jog_button(btn_plus, 1)
        btn_minus.grid(row=2, column=2, padx=2, pady=2, sticky="ew")
        btn_plus.grid(row=2, column=3, padx=2, pady=2, sticky="ew")

        ttk.Label(frm_cmd, text="定速方向:").grid(row=3, column=0, **pad)
        ttk.Combobox(
            frm_cmd,
            textvariable=self.dir_var,
            values=["positive", "negative"],
            state="readonly",
            width=10,
        ).grid(row=3, column=1, **pad)
        ttk.Button(frm_cmd, text="定速运动", command=self.const_speed_move).grid(
            row=3, column=2, columnspan=2, padx=4, pady=2, sticky="ew"
        )

        ttk.Button(frm_cmd, text="减速停止", command=self.decel_stop).grid(
            row=4, column=0, columnspan=2, padx=4, pady=2, sticky="ew"
        )
        ttk.Button(frm_cmd, text="立即停止", command=self.emergency_stop).grid(
            row=4, column=2, columnspan=2, padx=4, pady=2, sticky="ew"
        )

        ttk.Label(frm_cmd, text="设置坐标:").grid(row=5, column=0, **pad)
        ttk.Entry(frm_cmd, textvariable=self.set_pos_value, width=12).grid(
            row=5, column=1, **pad
        )
        ttk.Button(frm_cmd, text="设置当前位置", command=self.set_position).grid(
            row=5, column=2, columnspan=2, padx=4, pady=2, sticky="ew"
        )

        self._lbl_cur = ttk.Label(frm_cmd, text="")
        self._lbl_cur.grid(row=6, column=0, **pad)
        ttk.Label(frm_cmd, textvariable=self.current_pos, width=12).grid(
            row=6, column=1, columnspan=2, sticky="w"
        )

        self._lbl_rel = ttk.Label(frm_cmd, text="")
        self._lbl_rel.grid(row=7, column=0, **pad)
        ttk.Label(frm_cmd, textvariable=self.relative_pos, width=12).grid(
            row=7, column=1, columnspan=2, sticky="w"
        )
        ttk.Button(frm_cmd, text="相对清零", command=self.zero_relative).grid(
            row=7, column=3, padx=4, pady=2
        )

        self._refresh_labels()

    def _bind_jog_button(self, button: tk.Button, direction: int):
        state = {"job": None, "holding": False, "pressed": False}

        def _cancel_job():
            job = state["job"]
            if job is not None:
                button.after_cancel(job)
                state["job"] = None

        def _start_hold():
            state["job"] = None
            if not state["pressed"]:
                return
            state["holding"] = True
            self.start_jog(direction)

        def _press(_event):
            _cancel_job()
            state["holding"] = False
            state["pressed"] = True
            state["job"] = button.after(self.HOLD_JOG_DELAY_MS, _start_hold)

        def _release(_event):
            if not state["pressed"]:
                return
            state["pressed"] = False
            if state["job"] is not None:
                _cancel_job()
                self.step_move(direction)
            elif state["holding"]:
                self.stop_jog(immediate=True)
            state["holding"] = False

        button.bind("<ButtonPress-1>", _press)
        button.bind("<ButtonRelease-1>", _release)
        button.bind(
            "<Leave>",
            lambda event: _release(event)
            if state["pressed"] and (event.state & 0x0100)
            else None,
        )

    def _unit_symbol(self) -> str:
        return UNIT_LABELS.get(self.unit_var.get(), self.unit_var.get())

    def _refresh_labels(self):
        sym = self._unit_symbol()
        self._lbl_abs_target.config(text=f"绝对目标({sym}):")
        self._lbl_rel_target.config(text=f"相对距离({sym}):")
        self._lbl_step.config(text=f"点动步距({sym}):")
        self._lbl_cur.config(text=f"当前位置({sym}):")
        self._lbl_rel.config(text=f"相对位移({sym}):")

    def _on_unit_change(self):
        new_unit = self.unit_var.get()
        factor = UNIT_CONVERT.get((self._unit_prev, new_unit), 1.0)
        if factor != 1.0:
            vars_to_scale = [
                self.equiv_var,
                self.min_speed,
                self.max_speed,
                self.stop_speed,
                self.abs_target,
                self.rel_target,
                self.jog_step,
                self.set_pos_value,
                self.current_pos,
                self.relative_pos,
            ]
            for var in vars_to_scale:
                try:
                    var.set(float(var.get()) * factor)
                except Exception:
                    pass
            self.rel_zero *= factor
        self._unit_prev = new_unit
        self._refresh_labels()

    def _push_parameters(self):
        api = self.app.api
        api.set_pulse_mode(self.axis_id, int(self.pulse_mode.get()))
        api.set_equiv(self.axis_id, float(self.equiv_var.get()))
        api.set_profile(
            self.axis_id,
            float(self.min_speed.get()),
            float(self.max_speed.get()),
            float(self.acc.get()),
            float(self.dec.get()),
            float(self.stop_speed.get()),
            float(self.s_curve.get()),
        )

    def apply_parameters(self):
        self.app.exec_api(f"轴{self.axis_id} 参数下发", self._push_parameters)

    def _motion_call(self, title: str, fn, sync_profile: bool = True):
        def job():
            if sync_profile:
                self._push_parameters()
            fn()

        self.app.exec_api(f"轴{self.axis_id} {title}", job)

    def abs_move(self):
        target = float(self.abs_target.get())
        self._motion_call("绝对定位", lambda: self.app.api.move_absolute(self.axis_id, target))

    def rel_move(self):
        delta = float(self.rel_target.get())
        self._motion_call("相对定位", lambda: self.app.api.move_relative(self.axis_id, delta))

    def step_move(self, sign: int):
        step = float(self.jog_step.get()) * (1 if sign >= 0 else -1)
        self._motion_call("点动", lambda: self.app.api.move_relative(self.axis_id, step))

    def start_jog(self, sign: int):
        direction = 1 if sign >= 0 else 0
        if self._jogging and self._jog_direction == sign:
            return

        def job():
            self._push_parameters()
            self.app.api.vmove(self.axis_id, direction)

        if self.app.exec_api(f"轴{self.axis_id} 点动", job):
            self._jogging = True
            self._jog_direction = sign
            self.app.set_active_jog_panel(self)

    def stop_jog(self, immediate: bool = False):
        if not self._jogging:
            self.app.clear_active_jog_panel(self)
            return
        self._jogging = False
        self._jog_direction = 0
        self.app.clear_active_jog_panel(self)
        if not self.app.connected:
            return
        dec_time = 0.0 if immediate else max(0.0, float(self.dec.get()))
        self.app.exec_api(
            f"轴{self.axis_id} 点动停止",
            lambda: self.app.api.stop(self.axis_id, dec_time),
        )

    def const_speed_move(self):
        direction = 1 if self.dir_var.get() == "positive" else 0
        self._motion_call("定速运动", lambda: self.app.api.vmove(self.axis_id, direction))

    def decel_stop(self):
        self._motion_call(
            "减速停止",
            lambda: self.app.api.stop(self.axis_id, float(self.dec.get())),
            sync_profile=False,
        )

    def emergency_stop(self):
        self._motion_call("立即停止", lambda: self.app.api.emergency_stop(self.axis_id), sync_profile=False)

    def set_position(self):
        value = float(self.set_pos_value.get())

        def job():
            self.app.api.set_position(self.axis_id, value)
            self.rel_zero = value
            self.relative_pos.set(0.0)

        self.app.exec_api(f"轴{self.axis_id} 设置当前位置", job)

    def zero_relative(self):
        try:
            self.rel_zero = float(self.current_pos.get())
        except Exception:
            self.rel_zero = 0.0
        self.relative_pos.set(0.0)

    def refresh_feedback(self):
        if not self.app.connected:
            return
        try:
            pos = self.app.api.get_position(self.axis_id, float(self.equiv_var.get()))
        except SmcError:
            return
        self.current_pos.set(pos)
        self.relative_pos.set(pos - self.rel_zero)


class App(tk.Tk):
    def __init__(self, app_config: AppConfig | None = None):
        super().__init__()
        self.app_config = app_config or load_app_config()
        self.title("SMC600 GUI Final")
        self.geometry("1200x720")
        self.minsize(1024, 600)

        self.api = Smc600Api()
        self.connected = False
        self.poll_interval_ms = max(50, int(self.app_config.poll_interval_ms))
        self._active_jog_panel: AxisPanel | None = None

        self.card_no = tk.IntVar(value=int(self.app_config.card_no))
        self.link_type = tk.StringVar(value=self.app_config.link_type)
        self.ip_addr = tk.StringVar(value=self.app_config.ip_addr)
        self.com_port = tk.StringVar(value=self.app_config.com_port)
        self.baudrate = tk.IntVar(value=int(self.app_config.baudrate))
        self.status_var = tk.StringVar(value="未连接")

        self._build_ui()
        self.bind_all("<ButtonRelease-1>", self._handle_global_mouse_release, add="+")
        self.after(self.poll_interval_ms, self._refresh_positions)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def _build_ui(self):
        frm_conn = ttk.LabelFrame(self, text="连接")
        frm_conn.pack(fill=tk.X, padx=8, pady=6)

        ttk.Label(frm_conn, text="卡号:").grid(row=0, column=0, padx=4, pady=2)
        ttk.Entry(frm_conn, textvariable=self.card_no, width=6).grid(
            row=0, column=1, padx=4, pady=2
        )

        ttk.Label(frm_conn, text="方式:").grid(row=0, column=2, padx=4, pady=2)
        ttk.Combobox(
            frm_conn,
            textvariable=self.link_type,
            values=["Ethernet", "Serial"],
            state="readonly",
            width=10,
        ).grid(row=0, column=3, padx=4, pady=2)

        ttk.Label(frm_conn, text="IP 地址:").grid(row=1, column=0, padx=4, pady=2)
        ttk.Entry(frm_conn, textvariable=self.ip_addr, width=16).grid(
            row=1, column=1, padx=4, pady=2
        )

        ttk.Label(frm_conn, text="串口/波特率:").grid(row=1, column=2, padx=4, pady=2)
        ttk.Entry(frm_conn, textvariable=self.com_port, width=10).grid(
            row=1, column=3, padx=4, pady=2
        )
        ttk.Entry(frm_conn, textvariable=self.baudrate, width=10).grid(
            row=1, column=4, padx=4, pady=2
        )

        ttk.Button(frm_conn, text="连接", command=self.connect).grid(
            row=0, column=5, padx=8, pady=2
        )
        ttk.Button(frm_conn, text="断开", command=self.disconnect).grid(
            row=1, column=5, padx=8, pady=2
        )

        body = ttk.Frame(self)
        body.pack(fill=tk.BOTH, expand=True, padx=8, pady=6)

        defaults = self.app_config.axis_defaults
        self.panels: list[AxisPanel] = []
        for idx, dft in enumerate(defaults):
            panel = AxisPanel(body, self, idx, dft)
            panel.grid(row=0, column=idx, padx=6, pady=4, sticky="n")
            self.panels.append(panel)

        status_bar = ttk.Frame(self)
        status_bar.pack(fill=tk.X, padx=8, pady=4)
        ttk.Label(status_bar, textvariable=self.status_var).pack(anchor="w")

    def ensure_connected(self) -> bool:
        if self.connected:
            return True
        messagebox.showwarning("未连接", "请先连接控制卡")
        return False

    def exec_api(self, description: str, fn) -> bool:
        if not self.ensure_connected():
            return False
        try:
            fn()
            self.set_status(description)
            return True
        except SmcError as exc:
            messagebox.showerror("运动控制错误", f"{description} 失败\n{exc}")
            return False

    def set_status(self, msg: str):
        self.status_var.set(msg)

    def connect(self):
        if self.connected:
            messagebox.showinfo("提示", "已经连接")
            return
        card = int(self.card_no.get())
        link = self.link_type.get()
        address = self.ip_addr.get() if link == "Ethernet" else self.com_port.get()
        aux = 0 if link == "Ethernet" else int(self.baudrate.get())
        try:
            self.api.connect(card, link, address, aux)
        except SmcError as exc:
            messagebox.showerror("连接失败", str(exc))
            return
        self.connected = True
        for panel in self.panels:
            try:
                panel.apply_parameters()
            except Exception:
                pass
        self.set_status(f"卡 {card} 已连接")

    def disconnect(self):
        if not self.connected:
            return
        try:
            self.api.disconnect()
        except SmcError as exc:
            messagebox.showerror("断开失败", str(exc))
            return
        self.connected = False
        self.set_status("已断开")

    def _refresh_positions(self):
        if self.connected:
            for panel in self.panels:
                panel.refresh_feedback()
        self.after(self.poll_interval_ms, self._refresh_positions)

    def set_active_jog_panel(self, panel: AxisPanel):
        self._active_jog_panel = panel

    def clear_active_jog_panel(self, panel: AxisPanel):
        if self._active_jog_panel is panel:
            self._active_jog_panel = None

    def _handle_global_mouse_release(self, _event):
        if self._active_jog_panel:
            self._active_jog_panel.stop_jog(immediate=True)

    def on_close(self):
        try:
            self.disconnect()
        finally:
            self.destroy()


if __name__ == "__main__":
    App(load_app_config()).mainloop()
