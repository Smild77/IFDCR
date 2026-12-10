"""Minimal, READ-ONLY Modbus client (TCP, RTU, ASCII).

Only read function codes are implemented on purpose (FC03 / FC04).
There is no code path in this module that can write to a device.
"""
from __future__ import annotations

import socket
import struct
import time
from dataclasses import dataclass, field

FC_READ_HOLDING = 0x03
FC_READ_INPUT = 0x04
READ_ONLY_FCS = (FC_READ_HOLDING, FC_READ_INPUT)

# Result status values
OK = "ok"                    # valid data reply
EXCEPTION = "exception"      # valid exception reply (device is alive and talking)
NO_REPLY = "no_reply"        # nothing came back before the timeout
BAD_CHECK = "bad_check"      # a frame came back but CRC/LRC is wrong
GARBAGE = "garbage"          # bytes came back but no valid frame could be found
CONN_ERROR = "conn_error"    # TCP connect failed / reset

EXCEPTION_NAMES = {
    0x01: "illegal function",
    0x02: "illegal data address",
    0x03: "illegal data value",
    0x04: "slave device failure",
    0x0A: "gateway path unavailable",
    0x0B: "gateway target failed to respond",
}


@dataclass
class ReadResult:
    status: str
    registers: list[int] = field(default_factory=list)
    exception_code: int | None = None
    sent: bytes = b""
    received: bytes = b""
    detail: str = ""

    @property
    def alive(self) -> bool:
        """True when the far device answered with a well-formed frame."""
        return self.status in (OK, EXCEPTION)

    def describe(self) -> str:
        if self.status == OK:
            return f"OK {self.registers}"
        if self.status == EXCEPTION:
            name = EXCEPTION_NAMES.get(self.exception_code or 0, "unknown")
            return f"exception 0x{self.exception_code:02X} ({name})"
        return f"{self.status} {self.detail}".strip()


def _check_fc(fc: int) -> None:
    if fc not in READ_ONLY_FCS:
        raise ValueError(f"function code {fc} is not allowed: this tool is read-only")


def read_pdu(fc: int, address: int, count: int) -> bytes:
    _check_fc(fc)
    if not (0 <= address <= 0xFFFF) or not (1 <= count <= 125):
        raise ValueError("address/count out of range")
    return struct.pack(">BHH", fc, address, count)


# ---------------------------------------------------------------- RTU / ASCII

def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def lrc(data: bytes) -> int:
    return (-sum(data)) & 0xFF


def rtu_frame(unit: int, pdu: bytes) -> bytes:
    adu = bytes([unit]) + pdu
    return adu + struct.pack("<H", crc16(adu))


def ascii_frame(unit: int, pdu: bytes) -> bytes:
    body = bytes([unit]) + pdu
    return b":" + (body + bytes([lrc(body)])).hex().upper().encode() + b"\r\n"


def _parse_pdu(fc: int, pdu: bytes, count: int) -> tuple[str, list[int], int | None]:
    """pdu = function byte onward. Returns (status, regs, exc)."""
    if not pdu:
        return GARBAGE, [], None
    if pdu[0] == fc | 0x80 and len(pdu) >= 2:
        return EXCEPTION, [], pdu[1]
    if pdu[0] == fc and len(pdu) >= 2:
        n = pdu[1]
        data = pdu[2:2 + n]
        if n == 2 * count and len(data) == n:
            return OK, list(struct.unpack(f">{count}H", data)), None
    return GARBAGE, [], None


def parse_rtu(unit: int, fc: int, count: int, raw: bytes) -> ReadResult:
    if not raw:
        return ReadResult(NO_REPLY, received=raw)
    bad_crc_seen = False
    # The reply may be preceded by our own echo or line noise: try every offset.
    for start in range(len(raw)):
        if raw[start] != unit:
            continue
        for length in (5, 5 + 2 * count):
            frame = raw[start:start + length]
            if len(frame) != length:
                continue
            body, crc = frame[:-2], struct.unpack("<H", frame[-2:])[0]
            if body[1] not in (fc, fc | 0x80):
                continue
            if crc16(body) != crc:
                bad_crc_seen = True
                continue
            status, regs, exc = _parse_pdu(fc, body[1:], count)
            if status != GARBAGE:
                return ReadResult(status, regs, exc, received=raw)
    if bad_crc_seen:
        return ReadResult(BAD_CHECK, received=raw, detail="CRC mismatch")
    return ReadResult(GARBAGE, received=raw, detail="no valid RTU frame")


def parse_ascii(unit: int, fc: int, count: int, raw: bytes) -> ReadResult:
    if not raw:
        return ReadResult(NO_REPLY, received=raw)
    bad_lrc_seen = False
    for chunk in raw.split(b":")[1:]:
        line = chunk.split(b"\r\n")[0].strip()
        try:
            data = bytes.fromhex(line.decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            continue
        if len(data) < 3 or data[0] != unit:
            continue
        body, check = data[:-1], data[-1]
        if lrc(body) != check:
            bad_lrc_seen = True
            continue
        status, regs, exc = _parse_pdu(fc, body[1:], count)
        if status != GARBAGE:
            return ReadResult(status, regs, exc, received=raw)
    if bad_lrc_seen:
        return ReadResult(BAD_CHECK, received=raw, detail="LRC mismatch")
    return ReadResult(GARBAGE, received=raw, detail="no valid ASCII frame")


def serial_read(ser, mode: str, unit: int, address: int, count: int = 1,
                fc: int = FC_READ_HOLDING, timeout: float = 0.3) -> ReadResult:
    """Read registers over an already-open pyserial port. mode: 'RTU' or 'ASCII'."""
    pdu = read_pdu(fc, address, count)
    frame = rtu_frame(unit, pdu) if mode == "RTU" else ascii_frame(unit, pdu)
    ser.reset_input_buffer()
    ser.write(frame)
    ser.flush()
    expected = 5 + 2 * count  # RTU data reply length
    buf = bytearray()
    deadline = time.monotonic() + timeout
    last_rx = None
    raw = b""
    while time.monotonic() < deadline:
        chunk = ser.read(ser.in_waiting or 1)
        now = time.monotonic()
        if chunk:
            buf += chunk
            last_rx = now
            raw = bytes(buf)
            if raw.startswith(frame):        # some adapters echo what we send
                raw = raw[len(frame):]
            if mode == "RTU" and len(raw) >= expected:
                break
            if mode == "ASCII" and b":" in raw and raw.endswith(b"\r\n"):
                break
        elif last_rx and now - last_rx > 0.05:
            break  # line went quiet after some bytes: reply is over
    parser = parse_rtu if mode == "RTU" else parse_ascii
    res = parser(unit, fc, count, raw)
    res.sent = frame
    return res


# ---------------------------------------------------------------------- TCP

class TcpClient:
    """Read-only Modbus TCP client. One connection, many reads."""

    def __init__(self, host: str, port: int = 502, timeout: float = 2.0):
        self.host, self.port, self.timeout = host, port, timeout
        self.sock: socket.socket | None = None
        self._tid = 0

    def connect(self) -> None:
        self.close()
        self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self.sock.settimeout(self.timeout)

    def close(self) -> None:
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *exc):
        self.close()

    def _recv_exact(self, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("connection closed by device")
            buf += chunk
        return buf

    def read(self, unit: int, address: int, count: int = 1,
             fc: int = FC_READ_HOLDING, timeout: float | None = None) -> ReadResult:
        pdu = read_pdu(fc, address, count)
        self._tid = (self._tid + 1) & 0xFFFF
        frame = struct.pack(">HHHB", self._tid, 0, len(pdu) + 1, unit) + pdu
        if self.sock is None:
            # A failed/timed-out *connect* is a connection problem, not a silent device
            # (Windows reports a refused port as a connect timeout).
            try:
                self.connect()
            except OSError as e:
                self.close()
                return ReadResult(CONN_ERROR, sent=frame, detail=f"connect: {e}")
        try:
            self.sock.settimeout(timeout or self.timeout)
            self.sock.sendall(frame)
            while True:
                header = self._recv_exact(7)
                tid, proto, length, r_unit = struct.unpack(">HHHB", header)
                body = self._recv_exact(length - 1)
                if tid == self._tid:
                    break  # skip stale replies from earlier timed-out requests
        except socket.timeout:
            return ReadResult(NO_REPLY, sent=frame, detail="TCP timeout")
        except (OSError, ConnectionError) as e:
            self.close()
            return ReadResult(CONN_ERROR, sent=frame, detail=str(e))
        status, regs, exc = _parse_pdu(fc, body, count)
        return ReadResult(status, regs, exc, sent=frame, received=header + body)
