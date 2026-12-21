from ifdcr import delta, diagnosis, modbus
from ifdcr.session import Session, KIND_PLC_LAN
from fake_devices import encode_br4


def ifd(baud=9600, fmt="7E1", mode="ASCII", station=1, err=0, role_slave=False):
    regs = [0] * 14
    regs[0] = 0x0200
    regs[1] = 0x0100
    regs[4] = encode_br4(fmt, mode, role_slave)
    regs[5] = int(delta.BAUD_TO_KNOB[baud], 16) << 8
    regs[6] = station
    regs[9] = err
    return delta.IfdInfo(1, 0x0200, regs)


def net_ok(s, ip="10.0.0.5"):
    s.net.ran, s.net.adapter_up, s.net.adapter_speed = True, True, 100
    s.net.laptop_in_subnet = True
    s.net.ping_expected, s.net.used_ip, s.net.port_open = True, ip, True
    s.expected_ip = ip


def keys(fs):
    return [f.key for f in fs]


def test_all_good():
    s = Session()
    net_ok(s)
    s.ifd_read_tried, s.ifd = True, ifd()
    s.plc = delta.PlcProbe(delta.PLC_OK, 2, 0x1000, modbus.ReadResult(modbus.OK, [5]))
    fs = diagnosis.diagnose(s)
    assert diagnosis.root_cause(fs) is None and diagnosis.overall(fs) in ("pass", "info")
    assert "system_hint" in keys(fs)


def test_power_off_is_root_cause_before_network():
    s = Session()
    s.panel.power = "off"
    s.net.ran, s.net.adapter_up = True, False
    rc = diagnosis.root_cause(diagnosis.diagnose(s))
    assert rc.key == "power_off" and rc.owner == "site"


def test_factory_ip_means_vendor_never_set_ip():
    s = Session(expected_ip="10.1.2.3")
    s.net.ran, s.net.adapter_up, s.net.laptop_in_subnet = True, True, True
    s.net.ping_expected, s.net.ping_factory, s.net.used_ip = False, True, "192.168.1.5"
    s.net.port_open = True
    rc = diagnosis.root_cause(diagnosis.diagnose(s))
    assert rc.key == "ip_factory_default" and rc.owner == "vendor"


def test_crc_and_swapped_wires():
    s = Session()
    net_ok(s)
    s.panel.rs485 = "on"
    s.ifd_read_tried, s.ifd = True, ifd(err=0x04)
    s.plc = delta.PlcProbe(delta.PLC_CRC, 2, 0x1000)
    fs = diagnosis.diagnose(s)
    assert "rs485_swapped" in keys(fs) and "plc_crc" in keys(fs)
    assert "code_04" not in keys(fs)  # covered by plc_crc, not repeated
    assert diagnosis.root_cause(fs).key == "rs485_swapped"


def test_knob_vs_register_and_invalid_knobs():
    s = Session()
    net_ok(s)
    s.panel.baud, s.panel.fmt = "9", "4"       # 19200, invalid format code
    s.panel.addr_hi, s.panel.addr_lo = "F", "8"  # F8: outside 01-F7
    s.ifd_read_tried, s.ifd = True, ifd(baud=9600)
    k = keys(diagnosis.diagnose(s))
    assert "knob_vs_register" in k and "knob_fmt_invalid" in k and "knob_addr_invalid" in k


def test_switch_position_zero_is_a_warning_and_shows_real_value():
    s = Session()
    s.panel.addr_hi, s.panel.addr_lo, s.panel.baud = "0", "0", "0"
    fs = diagnosis.diagnose(s)
    lv = {f.key: f.level for f in fs}
    assert lv["knob_addr_zero"] == "warn" and lv["knob_baud_zero"] == "warn"
    assert "knob_addr_invalid" not in lv and "knob_baud_invalid" not in lv
    net_ok(s)
    s.ifd_read_tried, s.ifd = True, ifd(baud=115200, station=1)
    actual = [f for f in diagnosis.diagnose(s) if f.key == "knob_zero_actual"]
    assert {f.params["reg"] for f in actual} == {"115200 bps", "01"}
    assert "knob_vs_register" not in keys(diagnosis.diagnose(s))


def test_display_shows_address_is_ok():
    s = Session()
    s.panel.display, s.panel.addr_hi, s.panel.addr_lo = "01", "0", "1"
    fs = diagnosis.diagnose(s)
    assert keys(fs) == ["display_addr_ok"]
    s.panel.display = "F5"
    assert diagnosis.root_cause(diagnosis.diagnose(s)).key == "code_F5"


def test_plc_lan_skips_panel():
    s = Session(kind=KIND_PLC_LAN)
    s.panel.power = "off"
    net_ok(s)
    s.plc = delta.PlcProbe(delta.GATEWAY_SILENT, 1, 0)
    rc = diagnosis.root_cause(diagnosis.diagnose(s))
    assert rc.key == "plc_direct_silent"


def test_usb485_mismatch():
    from ifdcr.usb485 import Hit
    s = Session(plc_unit=2)
    s.ifd = ifd(baud=9600, fmt="7E1")
    s.usb485_hit = Hit(19200, "8N1", "RTU", 2, None)
    fs = diagnosis.diagnose(s)
    f = next(f for f in fs if f.key == "usb485_mismatch")
    assert "19200" in f.params["diffs"] and f.params["baud_knob"] == "9" and f.params["fmt_knob"] == "1"


def test_stale_br9_does_not_override_successful_probe():
    s = Session()
    net_ok(s)
    s.ifd_read_tried, s.ifd = True, ifd(err=0x0B)      # left over from an earlier failure
    s.plc = delta.PlcProbe(delta.PLC_OK, 2, 0x1000, modbus.ReadResult(modbus.OK, [1]))
    fs = diagnosis.diagnose(s)
    assert diagnosis.root_cause(fs) is None
    # but a hardware code in BR9 is still reported
    s.ifd = ifd(err=0xF3)
    assert diagnosis.root_cause(diagnosis.diagnose(s)).key == "code_F3"


def test_br9_slave_code_without_probe_is_reported():
    s = Session()
    net_ok(s)
    s.ifd_read_tried, s.ifd = True, ifd(err=0x04)
    assert "code_04" in keys(diagnosis.diagnose(s))


def test_wrong_laptop_subnet_is_root_cause_when_nothing_answers():
    s = Session(expected_ip="10.20.5.31")
    s.net.ran, s.net.adapter_up, s.net.laptop_in_subnet = True, True, False
    s.net.ping_expected, s.net.ping_factory = False, False
    assert diagnosis.root_cause(diagnosis.diagnose(s)).key == "laptop_wrong_subnet"


def _ok_probe():
    return delta.PlcProbe(delta.PLC_OK, 2, 0x1000, modbus.ReadResult(modbus.OK, [1]))


def test_speed_too_slow_is_root_cause_with_recommendation():
    s = Session()
    net_ok(s)
    s.ifd_read_tried, s.ifd, s.plc = True, ifd(), _ok_probe()
    s.speed = delta.SpeedResult(600, 50, 250, 12, 3000, 2000, baud=9600, recommend=57600)
    rc = diagnosis.root_cause(diagnosis.diagnose(s))
    assert rc.key == "speed_slow" and rc.params["rec_knob"] == "B" and rc.owner == "vendor"
    s.speed = delta.SpeedResult(100, 50, 250, 2, 500, 3000, baud=9600, recommend=9600)
    fs = diagnosis.diagnose(s)
    assert "speed_ok" in keys(fs) and diagnosis.root_cause(fs) is None


def test_switch_side_failure_after_direct_success_blames_network():
    from ifdcr.session import TAP_SWITCH
    direct = Session()
    net_ok(direct)
    direct.plc = _ok_probe()
    sw = Session(tap=TAP_SWITCH, expected_ip="10.0.0.5", previous=direct.snapshot())
    sw.net.ran, sw.net.adapter_up, sw.net.laptop_in_subnet = True, True, True
    fs = diagnosis.diagnose(sw)
    assert "no_ping_switch" in keys(fs)      # nothing answered from the switch...
    sw.plc = delta.PlcProbe(delta.TCP_FAIL, 2, 0x1000)
    rc = diagnosis.root_cause(diagnosis.diagnose(sw))
    assert rc.key == "path_switch_fail" and rc.owner == "it"


def test_switch_side_never_guesses_factory_ip():
    from ifdcr.session import TAP_SWITCH
    s = Session(tap=TAP_SWITCH, expected_ip="10.0.0.5")
    s.net.ran, s.net.adapter_up, s.net.laptop_in_subnet = True, True, True
    s.net.ping_factory = True   # even if something answered there
    k = keys(diagnosis.diagnose(s))
    assert "ip_factory_default" not in k and "no_ping_switch" in k


def test_both_sides_ok():
    from ifdcr.session import TAP_SWITCH
    direct = Session()
    net_ok(direct)
    direct.plc = _ok_probe()
    sw = Session(tap=TAP_SWITCH, previous=direct.snapshot())
    net_ok(sw)
    sw.plc = _ok_probe()
    k = keys(diagnosis.diagnose(sw))
    assert "path_both_ok" in k and "system_hint" in k


def test_ascii_8bit_leads_when_plc_silent():
    # Bench 21 Dec 2026: 8E1 ASCII gave 0x0B on every baud rate; 7E1 fixed it.
    s = Session()
    net_ok(s)
    s.ifd_read_tried, s.ifd = True, ifd(fmt="8E1")
    s.plc = delta.PlcProbe(delta.PLC_NO_ANSWER, 1, 0x1000, None)
    fs = diagnosis.diagnose(s)
    assert diagnosis.root_cause(fs).key == "ascii_8bit"
    assert "plc_no_answer" in keys(fs)
    # 7E1 and still silent: the usual no-answer, no format hint
    s.ifd = ifd(fmt="7E1")
    fs = diagnosis.diagnose(s)
    assert "ascii_8bit" not in keys(fs)
    assert diagnosis.root_cause(fs).key == "plc_no_answer"


def test_boot_codes_from_register_are_hidden():
    s = Session()
    net_ok(s)
    s.ifd_read_tried, s.ifd = True, ifd(err=0xF1)
    s.plc = _ok_probe()
    fs = diagnosis.diagnose(s)
    assert "code_F1" not in keys(fs) and "code_F0" not in keys(fs)


def test_target_is_laptop_own_ip():
    s = Session(expected_ip="169.254.84.236")
    s.net.ran, s.net.adapter_up, s.net.target_is_self = True, True, True
    fs = diagnosis.diagnose(s)
    assert diagnosis.root_cause(fs).key == "target_is_laptop"
    assert "ping_ok" not in keys(fs)


def test_known_good_settings_then_silent_points_to_wiring():
    # Bench 21 Dec 2026: 9600 7E1 answered, then D+ was pulled -> 0x0B on the same settings.
    s = Session()
    net_ok(s)
    s.ifd_read_tried, s.ifd = True, ifd(fmt="7E1")
    s.good_settings.add(s.current_setting())
    s.plc = delta.PlcProbe(delta.PLC_NO_ANSWER, 1, 0x1000, None)
    s.failed_checks = 1
    fs = diagnosis.diagnose(s)
    assert diagnosis.root_cause(fs).key == "plc_lost_same_settings"
    assert "plc_no_answer" not in keys(fs)


def test_stop_guessing_after_three():
    s = Session()
    net_ok(s)
    s.ifd_read_tried, s.ifd = True, ifd(fmt="7E1")
    s.plc = delta.PlcProbe(delta.PLC_NO_ANSWER, 1, 0x1000, None)
    s.failed_checks = 3            # first check + 2 guesses
    assert diagnosis.root_cause(diagnosis.diagnose(s)).key == "plc_no_answer"
    s.failed_checks = 4            # first check + 3 guesses
    assert diagnosis.root_cause(diagnosis.diagnose(s)).key == "check_wiring_after_guesses"
    s.guess_limit += 3             # "wiring is OK, try 3 more"
    assert diagnosis.root_cause(diagnosis.diagnose(s)).key == "plc_no_answer"
