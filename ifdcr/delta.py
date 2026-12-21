"""Delta-specific knowledge: IFD9506 / IFD9507 gateways and Delta PLCs.

Sources: Delta IFD9506 / IFD9507 instruction sheets and application manuals.
Everything here only READS from devices.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from . import modbus
from .modbus import TcpClient, ReadResult

log = logging.getLogger(__name__)

# ------------------------------------------------------------------ IFD models
MODEL_CODES = {0x0200: "IFD9506", 0x0201: "IFD9507"}

# Front-panel rotary switches (same on 9506 and 9507)
FORMAT_KNOB = {"0": "7N1", "1": "8N1", "2": "7O1", "3": "8O1", "6": "7E1", "7": "8E1",
               "8": "7N2", "9": "8N2", "A": "7O2", "B": "8O2", "E": "7E2", "F": "8E2"}
BAUD_KNOB = {"1": 110, "2": 150, "3": 300, "4": 600, "5": 1200, "6": 2400, "7": 4800,
             "8": 9600, "9": 19200, "A": 38400, "B": 57600, "C": 115200}
FORMAT_TO_KNOB = {v: k for k, v in FORMAT_KNOB.items()}
BAUD_TO_KNOB = {v: k for k, v in BAUD_KNOB.items()}
ADDRESS_MIN, ADDRESS_MAX = 0x01, 0xF7

# Codes on the 7-segment display (and in BR9). Text lives in the locale files.
# owner: vendor | it | site | hw | none
DISPLAY_CODES = {
    "F0": "none", "F1": "none", "F2": "site", "F3": "hw", "F4": "hw", "F5": "site",
    "F6": "it", "F7": "vendor", "E1": "site", "E2": "site", "E3": "site",
    "04": "vendor", "0B": "vendor", "01": "vendor", "02": "vendor", "03": "vendor",
}

# Basic registers we read (FC03, holding, 0-based addresses)
BR_COUNT = 14  # BR0..BR13


def knob_address(hi: str | None, lo: str | None) -> int | None:
    if hi is None or lo is None or hi == "" or lo == "":
        return None
    return int(hi + lo, 16)


@dataclass
class IfdInfo:
    unit: int                      # Modbus unit id that answered for the IFD itself
    model_code: int
    regs: list[int]

    @property
    def model(self) -> str:
        return MODEL_CODES.get(self.model_code, f"0x{self.model_code:04X}")

    @property
    def firmware(self) -> str:
        v = self.regs[1]
        return f"V{v >> 8:X}.{v & 0xFF:02X}"

    @property
    def station(self) -> int:
        return self.regs[6]

    @property
    def error_code(self) -> int:
        return self.regs[9]

    @property
    def error_text_code(self) -> str | None:
        """BR9 as it would appear on the display ('F5', '04'...), None when 0."""
        return None if self.error_code == 0 else f"{self.error_code:02X}"

    @property
    def rs485_baud(self) -> int | None:
        code = (self.regs[5] >> 8) & 0xFF   # high byte = COM2 (RS-485)
        return BAUD_KNOB.get(f"{code:X}")

    @property
    def rs232_baud(self) -> int | None:
        return BAUD_KNOB.get(f"{self.regs[5] & 0xFF:X}")

    @property
    def data_format(self) -> str | None:
        """Decoded from BR4 low byte: b0 data bits, b1-2 parity, b3 stop bits.
        (Verify on a real unit: the manual is not explicit about which COM it covers.)"""
        lo = self.regs[4] & 0xFF
        bits = 8 if lo & 0x01 else 7
        parity = {0b00: "N", 0b01: "O", 0b11: "E"}.get((lo >> 1) & 0b11)
        stop = 2 if lo & 0x08 else 1
        return f"{bits}{parity}{stop}" if parity else None

    @property
    def mode(self) -> str:
        return "RTU" if (self.regs[4] >> 8) & 0x01 else "ASCII"

    @property
    def rs485_role(self) -> str:
        return "slave" if (self.regs[4] >> 8) & 0x04 else "master"

    @property
    def timeout_ms(self) -> int:
        return self.regs[11]

    def summary(self) -> dict:
        return {"model": self.model, "firmware": self.firmware, "station": f"{self.station:02X}",
                "baud": self.rs485_baud, "format": self.data_format, "mode": self.mode,
                "role": self.rs485_role, "error": self.error_text_code or "-",
                "unit": self.unit, "raw": [f"{r:04X}" for r in self.regs]}


def read_ifd(client: TcpClient, unit_candidates: list[int]) -> tuple[IfdInfo | None, list[str]]:
    """Find the unit id the IFD answers its own registers on, read BR0..BR13.
    The manual does not say which unit id addresses the IFD itself, so we try a
    few and only accept a reply whose BR0 is a known model code."""
    trace = []
    tried = []
    for unit in unit_candidates:
        if unit in tried or not (0 <= unit <= 255):
            continue
        tried.append(unit)
        r = client.read(unit, 0x0000, BR_COUNT, timeout=1.5)
        trace.append(f"read BR0..13 unit={unit}: {r.describe()}")
        if r.status == modbus.CONN_ERROR:
            break
        if r.status == modbus.OK and r.registers and r.registers[0] in MODEL_CODES:
            info = IfdInfo(unit, r.registers[0], r.registers)
            log.info("IFD found on unit %s: %s", unit, info.summary())
            return info, trace
        if r.status == modbus.EXCEPTION:
            # Some firmware may refuse a 14-register block; try BR0 alone.
            r0 = client.read(unit, 0x0000, 1, timeout=1.5)
            trace.append(f"read BR0 unit={unit}: {r0.describe()}")
            if r0.status == modbus.OK and r0.registers[0] in MODEL_CODES:
                regs = [r0.registers[0]] + [0] * (BR_COUNT - 1)
                for i in range(1, BR_COUNT):
                    ri = client.read(unit, i, 1, timeout=1.0)
                    if ri.status == modbus.OK:
                        regs[i] = ri.registers[0]
                return IfdInfo(unit, regs[0], regs), trace
    return None, trace


# --------------------------------------------------------------- PLC probing
# Result kinds of a PLC probe
PLC_OK = "plc_ok"                     # PLC answered (data or Modbus exception)
PLC_NO_ANSWER = "plc_no_answer"       # gateway says target did not respond (0x0B)
PLC_CRC = "plc_crc"                   # gateway saw a reply with bad CRC -> settings mismatch
GATEWAY_PATH = "gateway_path"         # 0x0A: gateway cannot route
GATEWAY_SILENT = "gateway_silent"     # TCP ok but nothing came back at all
TCP_FAIL = "tcp_fail"                 # cannot connect / connection dropped
ID_CONFLICT = "id_conflict"           # PLC id equals the IFD's own station address


@dataclass
class PlcProbe:
    kind: str
    unit: int
    address: int
    result: ReadResult | None = None
    ifd_error_after: str | None = None   # BR9 read right after the probe
    trace: list[str] = field(default_factory=list)


def classify_gateway_reply(r: ReadResult, br9_after: str | None) -> str:
    if r.alive and not (r.status == modbus.EXCEPTION and r.exception_code in (0x0A, 0x0B)):
        return PLC_OK
    if br9_after == "04":
        return PLC_CRC
    if r.status == modbus.EXCEPTION and r.exception_code == 0x0B:
        return PLC_NO_ANSWER
    if r.status == modbus.EXCEPTION and r.exception_code == 0x0A:
        return GATEWAY_PATH
    if r.status == modbus.CONN_ERROR:
        return TCP_FAIL
    if br9_after == "0B":
        return PLC_NO_ANSWER
    return GATEWAY_SILENT


def probe_plc_via_ifd(client: TcpClient, ifd: IfdInfo | None, plc_unit: int,
                      address: int, fc: int = modbus.FC_READ_HOLDING,
                      attempts: int = 2) -> PlcProbe:
    # Only a real conflict if the IFD itself answered on the PLC's unit id:
    # then requests for the PLC would be served by the IFD instead.
    if ifd and plc_unit == ifd.unit:
        return PlcProbe(ID_CONFLICT, plc_unit, address)
    probe = PlcProbe(GATEWAY_SILENT, plc_unit, address)
    timeout = max(2.0, (ifd.timeout_ms / 1000 + 0.5) if ifd and ifd.timeout_ms else 2.0)
    r = None
    for i in range(attempts):
        r = client.read(plc_unit, address, 1, fc=fc, timeout=min(timeout, 7.0))
        probe.trace.append(f"probe PLC unit={plc_unit} addr={address} try{i + 1}: {r.describe()}")
        if r.alive or r.status == modbus.CONN_ERROR:
            break
    probe.result = r
    if ifd is not None and r is not None and r.status != modbus.CONN_ERROR:
        e = client.read(ifd.unit, 0x0009, 1, timeout=1.5)
        probe.trace.append(f"read BR9 after probe: {e.describe()}")
        if e.status == modbus.OK and e.registers[0]:
            probe.ifd_error_after = f"{e.registers[0]:02X}"
    probe.kind = classify_gateway_reply(r, probe.ifd_error_after)
    return probe


def probe_plc_direct(client: TcpClient, units: list[int], address: int,
                     fc: int = modbus.FC_READ_HOLDING) -> PlcProbe:
    """PLC with built-in Ethernet: try a few unit ids, any valid reply = alive."""
    last = None
    trace = []
    for u in units:
        r = client.read(u, address, 1, fc=fc, timeout=2.0)
        trace.append(f"probe PLC direct unit={u} addr={address}: {r.describe()}")
        last = (u, r)
        if r.alive:
            return PlcProbe(PLC_OK, u, address, r, trace=trace)
        if r.status == modbus.CONN_ERROR:
            return PlcProbe(TCP_FAIL, u, address, r, trace=trace)
    u, r = last if last else (units[0], None)
    return PlcProbe(GATEWAY_SILENT, u, address, r, trace=trace)


# ------------------------------------------------- what to try next (knobs)
# 115200 is common on Delta PLCs in the field, so it comes right after 9600.
COMMON_BAUDS = [9600, 115200, 19200, 38400, 57600, 4800, 2400]
FORMATS_BY_MODE = {
    # Delta PLCs talk Modbus ASCII 7E1 by default; RTU usually 8N1 / 8E1.
    "ASCII": ["7E1", "7O1", "7N2", "8N1", "8E1"],
    "RTU": ["8N1", "8E1", "8N2", "8O1"],
}


def next_suggestion(current_baud: int | None, current_fmt: str | None, mode: str,
                    tried: set[tuple[int, str]]) -> tuple[int, str] | None:
    """Next (baud, format) to try with the front knobs, most likely first.

    Bench finding: a wrong data format gives the same 0x0B "no answer" as a
    wrong baud rate, so walking baud rates with a wrong format never works.
    Start with the usual format for the mode (7E1 for ASCII, 8N1 for RTU),
    then the box's current format, then the rest; walk the baud rates inside
    each format, starting from the current baud rate."""
    formats = list(FORMATS_BY_MODE.get(mode, FORMATS_BY_MODE["ASCII"]))
    if current_fmt and current_fmt not in formats:
        formats.insert(1, current_fmt)
    elif current_fmt in formats[1:]:
        formats.remove(current_fmt)
        formats.insert(1, current_fmt)
    bauds = list(COMMON_BAUDS)
    if current_baud in bauds:
        bauds.remove(current_baud)
        bauds.insert(0, current_baud)
    seen = set(tried)
    if current_baud and current_fmt:
        seen.add((current_baud, current_fmt))
    for fmt in formats:
        for baud in bauds:
            if (baud, fmt) not in seen:
                return baud, fmt
    return None


def ascii_8bit(mode: str | None, fmt: str | None) -> bool:
    """ASCII mode with 8 data bits: allowed, but Delta PLCs use 7 bits in ASCII."""
    return mode == "ASCII" and bool(fmt) and fmt[0] == "8"


# ----------------------------------------------------------------- speed test
# A matching baud rate is not enough: if the system reads many registers per
# poll at a slow baud rate, each poll can take longer than the system timeout
# and the system sees "no data" even though every setting is correct.
SPEED_BAUDS = [9600, 19200, 38400, 57600, 115200]


def serial_time_ms(baud: int, fmt: str, mode: str, regs: int) -> float:
    """Theoretical RS-485 time for one FC03 request + reply of `regs` registers."""
    bits_per_char = 1 + int(fmt[0]) + (0 if fmt[1] == "N" else 1) + int(fmt[2])
    if mode == "ASCII":
        chars = 17 + (11 + 4 * regs)          # ':' + hex pairs + LRC + CRLF
    else:
        chars = 8 + (5 + 2 * regs) + 7        # frames + two 3.5-char silences
    return chars * bits_per_char / baud * 1000 + 10   # + ~10 ms PLC turnaround


def recommend_baud(total_regs: int, chunk: int, fmt: str, mode: str,
                   timeout_ms: float) -> int | None:
    """Lowest standard baud that reads everything in at most half the timeout."""
    requests = -(-total_regs // chunk)
    for b in SPEED_BAUDS:
        if requests * serial_time_ms(b, fmt, mode, chunk) <= timeout_ms * 0.5:
            return b
    return None


@dataclass
class SpeedResult:
    total_regs: int
    chunk: int                    # registers per request we managed to read
    chunk_ms: float               # measured time per request (median)
    requests: int
    total_ms: float               # estimated time for one full poll
    timeout_ms: float
    baud: int | None = None
    recommend: int | None = None  # baud that would be fast enough (IFD only)
    samples: list = field(default_factory=list)

    @property
    def ratio(self) -> float:
        return self.total_ms / self.timeout_ms if self.timeout_ms else 0.0


def speed_test(client: TcpClient, unit: int, address: int, fc: int, total_regs: int,
               sys_timeout_s: float, ifd: IfdInfo | None = None,
               chunk_max: int = 50, reps: int = 3, trace: list | None = None) -> SpeedResult | None:
    import time
    trace = trace if trace is not None else []
    total_regs = max(1, int(total_regs))
    sizes = [s for s in dict.fromkeys((min(total_regs, chunk_max), 10, 1)) if s <= total_regs]
    read_timeout = max(3.0, sys_timeout_s * 2)
    for size in sizes:
        if address + size > 0x10000:
            continue
        times = []
        for _ in range(reps):
            t0 = time.perf_counter()
            r = client.read(unit, address, size, fc=fc, timeout=read_timeout)
            dt = (time.perf_counter() - t0) * 1000
            trace.append(f"speed: read {size} regs -> {r.describe()[:40]} in {dt:.0f} ms")
            if r.status != modbus.OK:
                break
            times.append(dt)
        if times:
            times.sort()
            per = times[len(times) // 2]
            requests = -(-total_regs // size)
            res = SpeedResult(total_regs, size, per, requests, per * requests,
                              sys_timeout_s * 1000, samples=times)
            if ifd and ifd.rs485_baud and ifd.data_format:
                res.baud = ifd.rs485_baud
                res.recommend = recommend_baud(total_regs, size, ifd.data_format, ifd.mode,
                                               res.timeout_ms)
            return res
    return None
