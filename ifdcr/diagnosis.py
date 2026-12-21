"""Turn the facts in a Session into findings: what passed, what broke, who fixes it.
Pure logic, no I/O, no GUI (easy to unit-test)."""
from __future__ import annotations

from dataclasses import dataclass, field

from . import delta
from .delta import (BAUD_KNOB, FORMAT_KNOB, DISPLAY_CODES, ADDRESS_MIN, ADDRESS_MAX,
                    knob_address)
from .net import FACTORY_IP
from .session import Session, KIND_IFD, KIND_PLC_LAN, TAP_SWITCH, TAP_DIRECT

PASS, INFO, WARN, FAIL = "pass", "info", "warn", "fail"
LEVEL_RANK = {PASS: 0, INFO: 1, WARN: 2, FAIL: 3}
STAGES = ["panel", "laptop", "network", "ifd", "plc", "speed", "path"]
SLAVE_CODES = ("01", "02", "03", "04", "0B")


@dataclass
class Finding:
    stage: str
    level: str
    key: str                    # locale key: f.<key>.title / f.<key>.fix
    owner: str = "none"         # vendor | it | site | hw | none
    params: dict = field(default_factory=dict)


def _code_finding(stage: str, code: str, knob_addr: int | None, source: str) -> Finding | None:
    code = code.strip().upper()
    if not code:
        return None
    if len(code) == 1:
        code = "0" + code
    # 01..F7 is also the normal "my address" display
    if knob_addr is not None and code == f"{knob_addr:02X}":
        return Finding(stage, PASS, "display_addr_ok", params={"code": code})
    if code in DISPLAY_CODES:
        owner = DISPLAY_CODES[code]
        if owner == "none":
            level = INFO
        elif code in ("E1", "E2", "E3"):
            level = WARN
        elif code in ("01", "02", "03") and source == "display":
            level = WARN  # could just be an address we don't know
        else:
            level = FAIL
        return Finding(stage, level, f"code_{code}", owner, {"code": code, "source": source})
    try:
        v = int(code, 16)
        if ADDRESS_MIN <= v <= ADDRESS_MAX and source == "display":
            return Finding(stage, INFO, "display_addr_maybe", params={"code": code})
    except ValueError:
        pass
    return Finding(stage, WARN, "code_unknown", "none", {"code": code, "source": source})


def _panel(s: Session, out: list[Finding]) -> None:
    p = s.panel
    if p.power == "off":
        out.append(Finding("panel", FAIL, "power_off", "site"))
    elif p.power == "on":
        out.append(Finding("panel", PASS, "power_ok"))
    if p.link == "off":
        out.append(Finding("panel", FAIL, "link_off", "site"))
    elif p.link in ("on", "blink"):
        out.append(Finding("panel", PASS, "link_ok"))
    if p.rs485 == "on":
        out.append(Finding("panel", FAIL, "rs485_swapped", "vendor"))
    elif p.rs485 == "off":
        out.append(Finding("panel", INFO, "rs485_idle", "none"))
    elif p.rs485 == "blink":
        out.append(Finding("panel", PASS, "rs485_ok"))

    addr = knob_address(p.addr_hi, p.addr_lo)
    # Position 0 is not listed in Delta's tables. It is NOT called wrong: many boxes
    # treat 0 as "use the software setting". The device check shows what is really used.
    if addr == 0:
        out.append(Finding("panel", WARN, "knob_addr_zero", "vendor", {"addr": "00"}))
    elif addr is not None and not (ADDRESS_MIN <= addr <= ADDRESS_MAX):
        out.append(Finding("panel", FAIL, "knob_addr_invalid", "vendor", {"addr": f"{addr:02X}"}))
    if p.fmt and p.fmt not in FORMAT_KNOB:
        out.append(Finding("panel", FAIL, "knob_fmt_invalid", "vendor", {"knob": p.fmt}))
    if p.baud == "0":
        out.append(Finding("panel", WARN, "knob_baud_zero", "vendor", {"knob": "0"}))
    elif p.baud and p.baud not in BAUD_KNOB:
        out.append(Finding("panel", FAIL, "knob_baud_invalid", "vendor", {"knob": p.baud}))

    f = _code_finding("panel", p.display, addr, "display")
    if f:
        out.append(f)


def _laptop(s: Session, out: list[Finding]) -> None:
    n = s.net
    if not n.ran:
        return
    if n.adapter_up is False:
        out.append(Finding("laptop", FAIL, "laptop_link_down", "site", {"adapter": n.adapter}))
        return
    if n.adapter_up:
        out.append(Finding("laptop", PASS, "laptop_link_ok", params={"speed": n.adapter_speed or "?"}))
    if n.laptop_in_subnet is False:
        # If nothing answered, the laptop's IP range is the first thing to fix.
        level = FAIL if not n.used_ip else WARN
        out.append(Finding("laptop", level, "laptop_wrong_subnet", "site",
                           {"ip": s.expected_ip or FACTORY_IP}))


def _network(s: Session, out: list[Finding]) -> None:
    n = s.net
    if not n.ran or n.adapter_up is False:
        return
    exp = s.expected_ip
    if n.target_is_self:
        out.append(Finding("network", FAIL, "target_is_laptop", "site", {"ip": exp}))
        return
    if s.tap == TAP_SWITCH:
        # From the switch we only test the IP the system uses; no factory-IP guessing.
        if n.used_ip:
            out.append(Finding("network", PASS, "ping_ok", params={"ip": n.used_ip}))
            if n.port_open:
                out.append(Finding("network", PASS, "port_ok", params={"port": s.modbus_port}))
            elif n.port_open is False:
                out.append(Finding("network", FAIL, "port_closed_switch", "it",
                                   {"port": s.modbus_port, "ip": n.used_ip}))
        else:
            out.append(Finding("network", FAIL, "no_ping_switch", "it", {"expected": exp or "?"}))
        return
    if exp and n.ping_expected:
        out.append(Finding("network", PASS, "ping_ok", params={"ip": exp}))
    elif exp and n.ping_factory:
        out.append(Finding("network", FAIL, "ip_factory_default", "vendor",
                           {"expected": exp, "found": FACTORY_IP}))
    elif n.sweep_found and n.used_ip and n.used_ip != exp:
        out.append(Finding("network", FAIL if exp else INFO, "ip_wrong" if exp else "ip_found",
                           "vendor" if exp else "none", {"expected": exp, "found": n.used_ip}))
    elif not exp and n.ping_factory:
        out.append(Finding("network", INFO, "ip_found", params={"found": FACTORY_IP, "expected": ""}))
    elif not n.used_ip:
        out.append(Finding("network", FAIL, "no_ping", "vendor", {"expected": exp or FACTORY_IP}))
        return

    if n.used_ip:
        if n.port_open:
            out.append(Finding("network", PASS, "port_ok", params={"port": s.modbus_port}))
        elif n.port_open is False:
            out.append(Finding("network", FAIL, "port_closed", "vendor",
                               {"port": s.modbus_port, "ip": n.used_ip}))


def _ifd(s: Session, out: list[Finding]) -> None:
    if not s.ifd_read_tried:
        return
    info = s.ifd
    if info is None:
        if s.kind == KIND_IFD:
            out.append(Finding("ifd", FAIL, "ifd_not_found", "vendor", {"ip": s.net.used_ip}))
        return
    out.append(Finding("ifd", PASS, "ifd_ok", params=info.summary()))
    if s.kind == KIND_PLC_LAN:
        out.append(Finding("ifd", INFO, "kind_is_ifd", params={"model": info.model}))
    if info.rs485_role == "slave":
        out.append(Finding("ifd", WARN, "ifd_role_slave", "vendor"))
    code = info.error_text_code
    # BR9 keeps the last RS-485 error (04 / 0B / 01-03) even after it is fixed.
    # When the PLC was probed, the PLC finding (which uses BR9 read *after* the
    # probe) is the authority, so don't repeat or resurrect a stale slave code here.
    # F0/F1 (factory reset / booting) stay in BR9 long after boot on real boxes
    # (bench: F1 for the whole session), so they are never a live status.
    if code in ("F0", "F1"):
        code = None
    if code and not (s.plc is not None and code in SLAVE_CODES):
        f = _code_finding("ifd", code, None, "register")
        if f:
            out.append(f)
    # front knobs vs what the box is actually running
    p = s.panel
    if p.baud == "0" and info.rs485_baud:
        out.append(Finding("ifd", INFO, "knob_zero_actual",
                           params={"what": "BAUDRATE", "reg": f"{info.rs485_baud} bps"}))
    elif p.baud in BAUD_KNOB and info.rs485_baud and BAUD_KNOB[p.baud] != info.rs485_baud:
        out.append(Finding("ifd", WARN, "knob_vs_register", "site",
                           {"what": "baud", "knob": BAUD_KNOB[p.baud], "reg": info.rs485_baud}))
    if p.fmt in FORMAT_KNOB and info.data_format and FORMAT_KNOB[p.fmt] != info.data_format:
        out.append(Finding("ifd", WARN, "knob_vs_register", "site",
                           {"what": "format", "knob": FORMAT_KNOB[p.fmt], "reg": info.data_format}))
    addr = knob_address(p.addr_hi, p.addr_lo)
    if addr == 0 and info.station:
        out.append(Finding("ifd", INFO, "knob_zero_actual",
                           params={"what": "SLAVE ADDRESS", "reg": f"{info.station:02X}"}))
    elif addr is not None and info.station and addr != info.station:
        out.append(Finding("ifd", WARN, "knob_vs_register", "site",
                           {"what": "address", "knob": f"{addr:02X}", "reg": f"{info.station:02X}"}))


def _plc(s: Session, out: list[Finding]) -> None:
    pr = s.plc
    if pr is None:
        return
    params = {"unit": pr.unit, "address": pr.address}
    if s.ifd:
        params.update(baud=s.ifd.rs485_baud, fmt=s.ifd.data_format, mode=s.ifd.mode,
                      station=f"{s.ifd.station:02X}")
    k = pr.kind
    if k == delta.PLC_OK:
        detail = pr.result.describe() if pr.result else ""
        out.append(Finding("plc", PASS, "plc_ok", params={**params, "detail": detail}))
    elif k == delta.PLC_CRC:
        out.append(Finding("plc", FAIL, "plc_crc", "vendor", params))
    elif k in (delta.PLC_NO_ANSWER, delta.PLC_CRC, delta.GATEWAY_SILENT) and s.ifd \
            and s.setting_worked_before():
        # Same baud / format / mode / ID answered earlier: the settings are fine,
        # something physical changed (bench: D+ pulled -> 0x0B on known-good settings).
        out.append(Finding("plc", FAIL, "plc_lost_same_settings", "site", params))
    elif k in (delta.PLC_NO_ANSWER, delta.GATEWAY_SILENT) and s.ifd and s.lan_search_over():
        out.append(Finding("plc", FAIL, "lan_search_over", "vendor", params))
    elif k in (delta.PLC_NO_ANSWER, delta.GATEWAY_SILENT) and s.ifd and s.guesses_exhausted():
        out.append(Finding("plc", FAIL, "check_wiring_after_guesses", "site",
                           {**params, "n": s.guesses_used()}))
    elif k == delta.PLC_NO_ANSWER:
        if s.ifd and delta.ascii_8bit(s.ifd.mode, s.ifd.data_format):
            out.append(Finding("plc", WARN, "ascii_8bit", "vendor", {"fmt": s.ifd.data_format}))
        out.append(Finding("plc", FAIL, "plc_no_answer", "vendor", params))
    elif k == delta.GATEWAY_PATH:
        out.append(Finding("plc", FAIL, "gateway_path", "vendor", params))
    elif k == delta.ID_CONFLICT:
        out.append(Finding("plc", FAIL, "id_conflict", "vendor", params))
    elif k == delta.TCP_FAIL:
        out.append(Finding("plc", FAIL, "tcp_fail", "site", params))
    else:
        key = "plc_direct_silent" if s.kind == KIND_PLC_LAN and not s.ifd else "gateway_silent"
        out.append(Finding("plc", FAIL, key, "vendor", params))


def _usb485(s: Session, out: list[Finding]) -> None:
    hit = s.usb485_hit
    if hit is None:
        return
    params = {"baud": hit.baud, "fmt": hit.fmt, "mode": hit.mode, "unit": hit.unit,
              "baud_knob": delta.BAUD_TO_KNOB.get(hit.baud, "?"),
              "fmt_knob": delta.FORMAT_TO_KNOB.get(hit.fmt, "?")}
    out.append(Finding("plc", INFO, "usb485_found", params=params))
    ifd = s.ifd
    if ifd is None:
        return
    diffs = []
    if ifd.rs485_baud != hit.baud:
        diffs.append(f"baud {ifd.rs485_baud} → {hit.baud}")
    if ifd.data_format != hit.fmt:
        diffs.append(f"format {ifd.data_format} → {hit.fmt}")
    if ifd.mode != hit.mode:
        diffs.append(f"mode {ifd.mode} → {hit.mode}")
    if s.plc_unit != hit.unit:
        diffs.append(f"PLC ID {s.plc_unit} → {hit.unit}")
    if diffs:
        out.append(Finding("plc", FAIL, "usb485_mismatch", "vendor",
                           {**params, "diffs": ", ".join(diffs)}))


def _speed(s: Session, out: list[Finding]) -> None:
    sp = s.speed
    if sp is None:
        if s.speed_tried:
            out.append(Finding("speed", INFO, "speed_unknown", params={"regs": s.sys_regs}))
        return
    p = {"regs": sp.total_regs, "ms": round(sp.total_ms), "timeout": round(sp.timeout_ms),
         "chunk": sp.chunk, "req": sp.requests, "per": round(sp.chunk_ms),
         "baud": sp.baud or "-", "rec": sp.recommend or "-",
         "rec_knob": delta.BAUD_TO_KNOB.get(sp.recommend, "?") if sp.recommend else "?"}
    if sp.ratio > 1.0:
        key = "speed_slow" if sp.recommend and sp.baud and sp.recommend > sp.baud else "speed_slow_any"
        out.append(Finding("speed", FAIL, key, "vendor", p))
    elif sp.ratio > 0.5:
        key = "speed_warn" if sp.recommend and sp.baud and sp.recommend > sp.baud else "speed_warn_any"
        out.append(Finding("speed", WARN, key, "vendor", p))
    else:
        out.append(Finding("speed", PASS, "speed_ok", params=p))


def _path(s: Session, out: list[Finding]) -> None:
    prev = s.previous
    if not prev or prev.get("tap") == s.tap or s.plc is None:
        return
    cur = s.snapshot()
    direct, switch = (cur, prev) if s.tap == TAP_DIRECT else (prev, cur)
    p = {"t_direct": direct["time"], "t_switch": switch["time"]}
    if not direct["plc_ok"]:
        out.append(Finding("path", INFO, "path_direct_fail", params=p))
    elif not switch["plc_ok"]:
        out.append(Finding("path", FAIL, "path_switch_fail", "it", p))
    else:
        out.append(Finding("path", PASS, "path_both_ok", params=p))


def diagnose(s: Session) -> list[Finding]:
    out: list[Finding] = []
    if s.kind == KIND_IFD:
        _panel(s, out)
    _laptop(s, out)
    _network(s, out)
    _ifd(s, out)
    _plc(s, out)
    _usb485(s, out)
    _speed(s, out)
    _path(s, out)
    # Everything we can see works: point at what we cannot see from here.
    if s.plc is not None and s.plc.kind == delta.PLC_OK and not any(f.level == FAIL for f in out):
        out.append(Finding("path", INFO, "system_hint", params={"ip": s.net.used_ip or s.expected_ip}))
    return out


def overall(findings: list[Finding]) -> str:
    if not findings:
        return INFO
    return max((f.level for f in findings), key=lambda l: LEVEL_RANK[l])


def root_cause(findings: list[Finding]) -> Finding | None:
    """First failure in chain order (panel -> laptop -> network -> ifd -> plc)."""
    fails = [f for f in findings if f.level == FAIL]
    if not fails:
        return None
    # "Works at the box, fails from the switch" explains every other switch-side failure.
    for f in fails:
        if f.key == "path_switch_fail":
            return f
    first = sorted(fails, key=lambda f: STAGES.index(f.stage))[0]
    # PLC silent while the IFD runs ASCII with 8 data bits: the format is the
    # most likely fix, so lead with it (bench: 8E1 failed on every baud rate).
    if first.key == "plc_no_answer":
        for f in findings:
            if f.key == "ascii_8bit":
                return f
    return first
