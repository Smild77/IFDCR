import pytest

from ifdcr import modbus


def test_crc_known_vector():
    # 01 03 00 00 00 01 -> CRC bytes 84 0A
    assert modbus.rtu_frame(1, modbus.read_pdu(3, 0, 1)).hex() == "010300000001840a"


def test_ascii_frame_and_lrc():
    assert modbus.ascii_frame(1, modbus.read_pdu(3, 0x1000, 1)) == b":010310000001EB\r\n"


def test_write_function_codes_are_refused():
    for fc in (5, 6, 15, 16, 0x17):
        with pytest.raises(ValueError):
            modbus.read_pdu(fc, 0, 1)


def test_parse_rtu_ok_exception_badcrc_and_echo():
    req = modbus.rtu_frame(1, modbus.read_pdu(3, 0, 1))
    ok = modbus.rtu_frame(1, bytes([3, 2, 0x12, 0x34]))
    r = modbus.parse_rtu(1, 3, 1, req + ok)          # with a local echo in front
    assert r.status == modbus.OK and r.registers == [0x1234]
    exc = modbus.rtu_frame(1, bytes([0x83, 0x02]))
    r = modbus.parse_rtu(1, 3, 1, exc)
    assert r.status == modbus.EXCEPTION and r.exception_code == 2 and r.alive
    bad = ok[:-1] + bytes([ok[-1] ^ 0xFF])
    assert modbus.parse_rtu(1, 3, 1, bad).status == modbus.BAD_CHECK
    assert modbus.parse_rtu(1, 3, 1, b"").status == modbus.NO_REPLY
    assert modbus.parse_rtu(1, 3, 1, b"\x00\xff\x13").status == modbus.GARBAGE


def test_parse_ascii_ok_and_bad_lrc():
    ok = modbus.ascii_frame(5, bytes([3, 2, 0, 7]))
    r = modbus.parse_ascii(5, 3, 1, ok)
    assert r.status == modbus.OK and r.registers == [7]
    bad = ok.replace(ok[-4:-2], b"00")
    assert modbus.parse_ascii(5, 3, 1, bad).status == modbus.BAD_CHECK
