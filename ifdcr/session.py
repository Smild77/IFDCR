"""Everything collected during one check of one machine."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .delta import IfdInfo, PlcProbe, SpeedResult

KIND_IFD = "ifd"          # PLC -> RS-485 -> IFD9506/9507 -> LAN
KIND_PLC_LAN = "plc_lan"  # PLC with built-in Ethernet

TAP_DIRECT = "direct"     # laptop plugged straight into the IFD / PLC
TAP_SWITCH = "switch"     # laptop plugged into the network switch (system side)


@dataclass
class Panel:
    power: str | None = None      # "on" | "off" | None (not checked)
    rs485: str | None = None      # "off" | "on" | "blink" | None
    link: str | None = None       # "off" | "on" | "blink" | None
    display: str = ""             # e.g. "01", "F5"
    addr_hi: str = ""             # rotary switches, hex digit or ""
    addr_lo: str = ""
    fmt: str = ""
    baud: str = ""


@dataclass
class NetResult:
    adapter: str = ""
    adapter_up: bool | None = None
    adapter_speed: int = 0
    laptop_in_subnet: bool | None = None
    ping_expected: bool | None = None
    ping_factory: bool | None = None
    sweep_found: list[str] = field(default_factory=list)
    used_ip: str = ""
    port_open: bool | None = None
    mac: str = ""
    target_is_self: bool = False
    ran: bool = False


@dataclass
class Session:
    started: datetime = field(default_factory=datetime.now)
    machine: str = ""
    kind: str = KIND_IFD
    expected_ip: str = ""
    plc_unit: int = 1
    probe_address: int = 0x1000      # D0 on Delta DVP PLCs
    probe_fc: int = 3
    modbus_port: int = 502
    tap: str = TAP_DIRECT
    sys_regs: int = 100              # registers the system reads per poll
    sys_timeout: float = 3.0         # system timeout in seconds
    adapter: str = ""
    panel: Panel = field(default_factory=Panel)
    net: NetResult = field(default_factory=NetResult)
    ifd: IfdInfo | None = None
    ifd_read_tried: bool = False
    plc: PlcProbe | None = None
    speed: SpeedResult | None = None
    speed_tried: bool = False
    previous: dict | None = None     # snapshot of the check from the other side (direct/switch)
    tried_settings: set = field(default_factory=set)   # (baud, fmt) tried with the knobs
    good_settings: set = field(default_factory=set)    # (baud, fmt, mode, unit) the PLC answered on
    failed_checks: int = 0           # device checks where the IFD answered but the PLC did not
    guess_limit: int = 3             # knob suggestions before we say "check the wiring"
    wiring_checked: bool = False     # user confirmed the wiring after the first stop
    knob_mismatch: tuple | None = None   # ((baud, fmt) now, (baud, fmt) suggested) if not turned
    usb485_hit: object | None = None
    trace: list[str] = field(default_factory=list)

    def reset_results(self) -> None:
        self.net = NetResult()
        self.ifd = None
        self.ifd_read_tried = False
        self.plc = None
        self.speed = None
        self.speed_tried = False

    def snapshot(self) -> dict:
        """What the comparison between direct and switch-side checks needs."""
        from .delta import PLC_OK
        return {"tap": self.tap, "time": self.started.strftime("%H:%M"),
                "ping_ok": bool(self.net.used_ip),
                "plc_ok": bool(self.plc and self.plc.kind == PLC_OK),
                "ip": self.net.used_ip}

    def current_setting(self) -> tuple | None:
        if not self.ifd:
            return None
        return (self.ifd.rs485_baud, self.ifd.data_format, self.ifd.mode, self.plc_unit)

    def setting_worked_before(self) -> bool:
        cur = self.current_setting()
        return cur is not None and cur in self.good_settings

    def record_check(self, ok: bool, pending: tuple | None) -> None:
        """Book-keeping after one device check through the IFD.

        ok      -- the PLC answered
        pending -- the (baud, fmt) we had asked the user to set, if any
        """
        cur = self.current_setting()
        self.knob_mismatch = None
        if cur is None:
            return
        if ok:
            # Start fresh next time: counters only make sense within one failure.
            self.good_settings.add(cur)
            self.tried_settings.clear()
            self.failed_checks = 0
            self.guess_limit = 3
            self.wiring_checked = False
            return
        now = (cur[0], cur[1])
        self.tried_settings.add(now)
        if pending and now != tuple(pending):
            # The box is not on the suggested setting: the switches were not
            # turned (or turned wrong). Not a guess, ask again.
            self.knob_mismatch = (now, tuple(pending))
            return
        self.failed_checks += 1

    def wiring_fixed(self) -> None:
        """User checked / fixed the wiring: settings tried on a broken cable prove
        nothing (bench: the right setting was crossed off while D+ was pulled)."""
        self.tried_settings.clear()
        self.failed_checks = 1         # the current setting stays "the first check"
        self.guess_limit = 3
        self.wiring_checked = True
        self.knob_mismatch = None

    def lan_search_over(self) -> bool:
        return self.wiring_checked and self.guesses_exhausted()

    def guesses_used(self) -> int:
        """Knob suggestions already tried: every failed check after the first one."""
        return max(0, self.failed_checks - 1)

    def guesses_exhausted(self) -> bool:
        return self.guesses_used() >= self.guess_limit
