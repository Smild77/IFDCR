"""Everything collected during one check of one machine."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .delta import IfdInfo, PlcProbe

KIND_IFD = "ifd"          # PLC -> RS-485 -> IFD9506/9507 -> LAN
KIND_PLC_LAN = "plc_lan"  # PLC with built-in Ethernet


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
    adapter: str = ""
    panel: Panel = field(default_factory=Panel)
    net: NetResult = field(default_factory=NetResult)
    ifd: IfdInfo | None = None
    ifd_read_tried: bool = False
    plc: PlcProbe | None = None
    tried_settings: set = field(default_factory=set)   # (baud, fmt) tried with the knobs
    usb485_hit: object | None = None
    trace: list[str] = field(default_factory=list)

    def reset_results(self) -> None:
        self.net = NetResult()
        self.ifd = None
        self.ifd_read_tried = False
        self.plc = None
