"""Simulated Delta IFD9506/9507 gateway and Delta PLCs for tests (Modbus TCP)."""
from __future__ import annotations

import socket
import struct
import threading
from dataclasses import dataclass, field

from ifdcr import delta


def encode_br4(fmt: str, mode: str, slave_role: bool = False) -> int:
    bits, parity, stop = int(fmt[0]), fmt[1], int(fmt[2])
    lo = (1 if bits == 8 else 0) | ({"N": 0b00, "O": 0b01, "E": 0b11}[parity] << 1) | \
         ((1 if stop == 2 else 0) << 3)
    hi = (1 if mode == "RTU" else 0) | ((1 if slave_role else 0) << 2)
    return (hi << 8) | lo


@dataclass
class FakePlc:
    unit: int = 1
    baud: int = 9600
    fmt: str = "7E1"
    mode: str = "ASCII"
    value: int = 1234
    wired: bool = True          # False = RS-485 wires broken


@dataclass
class FakeIfdConfig:
    model_code: int = 0x0200
    station: int = 0x01
    baud: int = 9600
    fmt: str = "7E1"
    mode: str = "ASCII"
    slave_role: bool = False
    self_units: set = field(default_factory=lambda: {0x01})   # unit ids answering for the IFD itself
    plc: FakePlc | None = field(default_factory=FakePlc)
    silent: bool = False                                     # accept TCP but never answer
    serial_delay: bool = False                               # simulate real RS-485 transfer time


class _Server:
    def __init__(self):
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.requests: list[tuple[int, int, int, int]] = []   # (unit, fc, addr, count)
        self._stop = False
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        with conn:
            while True:
                try:
                    hdr = conn.recv(7)
                    if len(hdr) < 7:
                        return
                    tid, proto, length, unit = struct.unpack(">HHHB", hdr)
                    pdu = conn.recv(length - 1)
                except OSError:
                    return
                fc = pdu[0]
                addr, count = struct.unpack(">HH", pdu[1:5])
                self.requests.append((unit, fc, addr, count))
                if fc not in (3, 4):
                    raise AssertionError(f"tool sent a non-read function code {fc}!")
                reply = self.handle(unit, fc, addr, count)
                if reply is None:
                    continue
                conn.sendall(struct.pack(">HHHB", tid, 0, len(reply) + 1, unit) + reply)

    def handle(self, unit, fc, addr, count) -> bytes | None:
        raise NotImplementedError

    @staticmethod
    def data(fc, regs):
        return bytes([fc, 2 * len(regs)]) + b"".join(struct.pack(">H", r) for r in regs)

    @staticmethod
    def exc(fc, code):
        return bytes([fc | 0x80, code])

    def close(self):
        self._stop = True
        self.sock.close()


class FakeIfd(_Server):
    def __init__(self, cfg: FakeIfdConfig):
        self.cfg = cfg
        self.br9 = 0
        super().__init__()

    def regs(self):
        c = self.cfg
        r = [0] * 14
        r[0] = c.model_code
        r[1] = 0x0110
        r[4] = encode_br4(c.fmt, c.mode, c.slave_role)
        r[5] = (int(delta.BAUD_TO_KNOB[c.baud], 16) << 8) | 0x08
        r[6] = c.station
        r[9] = self.br9
        r[11] = 1000
        return r

    def handle(self, unit, fc, addr, count):
        c = self.cfg
        if c.silent:
            return None
        if unit in c.self_units:
            regs = self.regs()
            if fc != 3 or addr + count > len(regs):
                return self.exc(fc, 0x02)
            return self.data(fc, regs[addr:addr + count])
        plc = c.plc
        if plc is None or not plc.wired or plc.unit != unit or plc.baud != c.baud:
            self.br9 = 0x0B
            return self.exc(fc, 0x0B)
        if plc.fmt != c.fmt or plc.mode != c.mode:
            self.br9 = 0x04          # bytes came back, CRC/LRC wrong
            return self.exc(fc, 0x0B)
        self.br9 = 0
        if c.serial_delay:
            import time
            time.sleep(delta.serial_time_ms(c.baud, c.fmt, c.mode, count) / 1000)
        return self.data(fc, [plc.value] * count)


class FakeLanPlc(_Server):
    def __init__(self, unit=1, value=42):
        self.unit, self.value = unit, value
        super().__init__()

    def handle(self, unit, fc, addr, count):
        if unit not in (self.unit, 255):
            return None
        if addr >= 0x9000:
            return self.exc(fc, 0x02)
        return self.data(fc, [self.value] * count)


class FakeSerial:
    """In-memory serial port that behaves like a PLC on RS-485 (for usb485.scan)."""

    def __init__(self, plc: FakePlc, baud: int, fmt: str):
        self.plc, self.baud, self.fmt = plc, baud, fmt
        self._rx = b""
        self.in_waiting = 0

    def reset_input_buffer(self):
        self._rx = b""

    def write(self, frame: bytes):
        from ifdcr import modbus
        p = self.plc
        if not p.wired or self.baud != p.baud:
            return
        if self.fmt != p.fmt:
            self._rx = b"\x00\xff\x13\x88\x7f"   # garbled
            return
        mode = "ASCII" if frame.startswith(b":") else "RTU"
        if mode != p.mode:
            return
        if mode == "RTU":
            unit, pdu = frame[0], frame[1:-2]
        else:
            body = bytes.fromhex(frame[1:-2].decode())
            unit, pdu = body[0], body[1:-1]
        if unit != p.unit:
            return
        reply_pdu = bytes([pdu[0], 2]) + struct.pack(">H", p.value)
        self._rx = (modbus.rtu_frame(unit, reply_pdu) if mode == "RTU"
                    else modbus.ascii_frame(unit, reply_pdu))

    def flush(self):
        pass

    def read(self, n):
        out, self._rx = self._rx[:max(n, len(self._rx))], b""
        return out

    def close(self):
        pass
