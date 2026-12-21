import pytest

from ifdcr import delta, modbus
from fake_devices import FakeIfd, FakeIfdConfig, FakePlc, FakeLanPlc


@pytest.fixture
def make_ifd():
    servers = []

    def _make(**kw):
        s = FakeIfd(FakeIfdConfig(**kw))
        servers.append(s)
        return s, modbus.TcpClient("127.0.0.1", s.port, timeout=1.0)
    yield _make
    for s in servers:
        s.close()


def test_read_ifd_decodes_registers(make_ifd):
    srv, c = make_ifd(model_code=0x0201, station=0x01, baud=19200, fmt="8N1", mode="RTU")
    info, trace = delta.read_ifd(c, [1, 255, 0])
    assert info and info.model == "IFD9507" and info.unit == 1
    assert info.rs485_baud == 19200 and info.data_format == "8N1" and info.mode == "RTU"
    assert info.firmware == "V1.10" and info.station == 1 and info.rs485_role == "master"


def test_read_ifd_finds_self_unit_when_not_first(make_ifd):
    srv, c = make_ifd(self_units={255}, station=3)
    info, trace = delta.read_ifd(c, [3, 255, 0])
    assert info and info.unit == 255
    assert any("unit=3" in line for line in trace)


def test_plc_ok_through_gateway(make_ifd):
    srv, c = make_ifd()
    info, _ = delta.read_ifd(c, [1])
    srv.cfg.plc.unit = 2
    p = delta.probe_plc_via_ifd(c, info, plc_unit=2, address=0x1000)
    assert p.kind == delta.PLC_OK and p.result.registers == [1234]


def test_baud_mismatch_is_no_answer_and_format_mismatch_is_crc(make_ifd):
    srv, c = make_ifd(station=1, plc=FakePlc(unit=2, baud=19200))
    info, _ = delta.read_ifd(c, [1])
    assert delta.probe_plc_via_ifd(c, info, 2, 0x1000).kind == delta.PLC_NO_ANSWER
    srv.cfg.plc.baud = 9600
    srv.cfg.plc.fmt = "8N1"
    p = delta.probe_plc_via_ifd(c, info, 2, 0x1000)
    assert p.kind == delta.PLC_CRC and p.ifd_error_after == "04"


def test_id_conflict(make_ifd):
    srv, c = make_ifd(station=1)
    info, _ = delta.read_ifd(c, [1])
    assert delta.probe_plc_via_ifd(c, info, 1, 0x1000).kind == delta.ID_CONFLICT


def test_silent_gateway_and_tcp_fail(make_ifd):
    srv, c = make_ifd(silent=True)
    c.timeout = 0.5
    p = delta.probe_plc_via_ifd(c, None, 2, 0x1000, attempts=1)
    assert p.kind == delta.GATEWAY_SILENT
    dead = modbus.TcpClient("127.0.0.1", 1, timeout=0.5)
    assert delta.probe_plc_via_ifd(dead, None, 2, 0).kind == delta.TCP_FAIL


def test_direct_lan_plc_and_not_an_ifd():
    srv = FakeLanPlc(unit=1)
    try:
        c = modbus.TcpClient("127.0.0.1", srv.port, timeout=0.5)
        info, _ = delta.read_ifd(c, [255, 0])
        assert info is None
        p = delta.probe_plc_direct(c, [1, 0], 0x1000)
        assert p.kind == delta.PLC_OK and p.unit == 1
        # 'illegal address' still proves the PLC is alive
        p = delta.probe_plc_direct(c, [1], 0x9100)
        assert p.kind == delta.PLC_OK
    finally:
        srv.close()


def test_next_suggestion_walks_bauds_then_formats():
    tried = set()
    order = []
    for _ in range(9):
        s = delta.next_suggestion(9600, "7E1", "ASCII", tried)
        order.append(s)
        tried.add(s)
    assert order[0] == (115200, "7E1")  # most common after 9600
    assert all(f == "7E1" for _, f in order[:6])
    assert order[6][1] != "7E1"
    assert (9600, "7E1") not in order
    for baud, fmt in order:
        assert delta.BAUD_TO_KNOB[baud] and delta.FORMAT_TO_KNOB[fmt]


def test_next_suggestion_fixes_format_first():
    # Bench 21 Dec 2026: IFD at 1200 8E1 ASCII, PLC at 9600 7E1. Walking baud
    # rates with 8E1 never worked; the first suggestion must change the format.
    assert delta.next_suggestion(1200, "8E1", "ASCII", set()) == (9600, "7E1")
    assert delta.next_suggestion(9600, "8E1", "ASCII", set()) == (9600, "7E1")
    # the box's own format still comes right after the usual one
    tried = {(b, "7E1") for b in delta.COMMON_BAUDS}
    assert delta.next_suggestion(9600, "8E1", "ASCII", tried)[1] == "8E1"


def test_ascii_8bit():
    assert delta.ascii_8bit("ASCII", "8E1")
    assert not delta.ascii_8bit("ASCII", "7E1")
    assert not delta.ascii_8bit("RTU", "8N1")


def test_scan_never_sends_write_codes(make_ifd):
    srv, c = make_ifd()
    info, _ = delta.read_ifd(c, [1, 255, 0])
    delta.probe_plc_via_ifd(c, info, 2, 0x1000)
    assert all(fc in (3, 4) for _, fc, _, _ in srv.requests)


def test_no_conflict_when_ifd_answers_on_another_unit(make_ifd):
    srv, c = make_ifd(station=1, self_units={255}, plc=FakePlc(unit=1, baud=9600))
    info, _ = delta.read_ifd(c, [255])
    assert info.station == 1 and info.unit == 255
    assert delta.probe_plc_via_ifd(c, info, 1, 0x1000).kind == delta.PLC_OK


def test_speed_test_measures_and_recommends(make_ifd):
    # 9600 7E1 ASCII: ~248 ms per 50 registers on the wire
    srv, c = make_ifd(station=1, plc=FakePlc(unit=2), serial_delay=True)
    info, _ = delta.read_ifd(c, [1])
    fast = delta.speed_test(c, 2, 0x1000, 3, total_regs=100, sys_timeout_s=3.0, ifd=info, reps=1)
    assert fast.chunk == 50 and fast.requests == 2 and 400 < fast.total_ms < 900
    assert fast.ratio < 0.5
    slow = delta.speed_test(c, 2, 0x1000, 3, total_regs=600, sys_timeout_s=2.0, ifd=info, reps=1)
    assert slow.ratio > 1.0 and slow.recommend == 38400 and slow.baud == 9600


def test_speed_test_none_when_unreadable(make_ifd):
    srv, c = make_ifd(station=1, plc=FakePlc(unit=2, wired=False))
    info, _ = delta.read_ifd(c, [1])
    assert delta.speed_test(c, 2, 0x1000, 3, 100, 3.0, info, reps=1) is None
