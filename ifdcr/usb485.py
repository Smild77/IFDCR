"""Optional: talk to a PLC directly with a USB-RS485 adapter and find its
baud rate / data format / mode / station id. Read-only (FC03)."""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

from . import modbus

log = logging.getLogger(__name__)

ALL_BAUDS = [9600, 19200, 38400, 115200, 57600, 4800, 2400, 1200, 600, 300]
# (mode, format) combos, most common for Delta PLCs first
COMBOS = [("ASCII", "7E1"), ("RTU", "8N1"), ("RTU", "8E1"), ("ASCII", "7O1"),
          ("RTU", "8N2"), ("ASCII", "7N2"), ("RTU", "8O1"), ("ASCII", "8N1"),
          ("ASCII", "7E2"), ("RTU", "8E2")]


def list_ports() -> list[tuple[str, str]]:
    from serial.tools import list_ports as lp
    return [(p.device, p.description) for p in lp.comports()]


@dataclass
class Hit:
    baud: int
    fmt: str
    mode: str
    unit: int
    result: modbus.ReadResult


def _open(port: str, baud: int, fmt: str):
    import serial
    bits, parity, stop = int(fmt[0]), fmt[1], int(fmt[2])
    return serial.Serial(port=port, baudrate=baud, bytesize=bits, parity=parity,
                         stopbits=stop, timeout=0.02)


def scan(port: str, units: list[int], address: int = 0x1000,
         bauds: list[int] | None = None, combos: list[tuple[str, str]] | None = None,
         timeout: float = 0.3, progress=None, stop: threading.Event | None = None,
         serial_factory=None):
    """Try every combination until a PLC answers.
    Returns (hit or None, noisy) where noisy lists settings that produced bytes but
    no valid frame (often 'close, but wrong parity/baud')."""
    bauds = bauds or ALL_BAUDS
    combos = combos or COMBOS
    opener = serial_factory or _open
    total = len(bauds) * len(combos) * len(units)
    n = 0
    noisy: list[tuple[int, str, str]] = []
    for baud in bauds:
        for mode, fmt in combos:
            if mode == "RTU" and fmt[0] != "8":
                continue
            try:
                ser = opener(port, baud, fmt)
            except Exception as e:  # port busy / unplugged
                log.error("cannot open %s: %s", port, e)
                raise
            try:
                for unit in units:
                    if stop is not None and stop.is_set():
                        return None, noisy
                    n += 1
                    if progress:
                        progress(n, total, baud, fmt, mode, unit)
                    r = modbus.serial_read(ser, mode, unit, address, 1, timeout=timeout)
                    log.debug("usb485 %s %s %s unit=%s -> %s raw=%s", baud, fmt, mode, unit,
                              r.describe(), r.received.hex())
                    if r.alive:
                        return Hit(baud, fmt, mode, unit, r), noisy
                    if r.status in (modbus.BAD_CHECK, modbus.GARBAGE):
                        noisy.append((baud, fmt, mode))
            finally:
                ser.close()
    return None, noisy
