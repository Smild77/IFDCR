from ifdcr import usb485
from fake_devices import FakePlc, FakeSerial


def _factory(plc):
    return lambda port, baud, fmt: FakeSerial(plc, baud, fmt)


def test_scan_finds_ascii_plc():
    plc = FakePlc(unit=3, baud=19200, fmt="7E1", mode="ASCII")
    hit, noisy = usb485.scan("FAKE", [1, 3], 0x1000, serial_factory=_factory(plc), timeout=0.05)
    assert hit and (hit.baud, hit.fmt, hit.mode, hit.unit) == (19200, "7E1", "ASCII", 3)


def test_scan_finds_rtu_plc_and_reports_noise():
    plc = FakePlc(unit=1, baud=38400, fmt="8E1", mode="RTU")
    hit, noisy = usb485.scan("FAKE", [1], 0x1000, serial_factory=_factory(plc), timeout=0.05)
    assert hit and (hit.baud, hit.fmt, hit.mode) == (38400, "8E1", "RTU")
    assert noisy  # same baud, wrong format gave garbled bytes on the way


def test_scan_no_plc():
    plc = FakePlc(wired=False)
    hit, noisy = usb485.scan("FAKE", [1], 0, bauds=[9600, 19200],
                             serial_factory=_factory(plc), timeout=0.02)
    assert hit is None and not noisy
