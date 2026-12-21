"""Append one row per check to IFDCR_results.xlsx (only when the user chooses Save)."""
from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment

from .diagnosis import Finding, overall, root_cause
from .i18n import t, has
from .paths import data_dir
from .session import Session

FILE_NAME = "IFDCR_results.xlsx"
HEADERS = ["Date/Time", "Machine", "Device type", "Laptop at", "Expected IP", "Found IP", "MAC",
           "IFD model", "Firmware", "IFD station", "RS-485 baud", "Data format", "Mode",
           "PLC ID", "PLC result", "Speed", "Compared with", "Overall", "Main problem",
           "Fix at", "What to do", "Who fixes", "All findings", "Note"]
WIDTHS = {"Date/Time": 17, "Machine": 14, "Device type": 12, "Laptop at": 10, "Expected IP": 14,
          "Found IP": 14, "MAC": 17, "Main problem": 40, "All findings": 70, "Note": 25,
          "Speed": 22, "Compared with": 16, "Fix at": 36, "What to do": 50}
FILLS = {"pass": "C6EFCE", "info": "DDEBF7", "warn": "FFEB9C", "fail": "FFC7CE"}


def results_path() -> Path:
    return data_dir() / FILE_NAME


def save(session: Session, findings: list[Finding], note: str = "") -> Path:
    path = results_path()
    if path.exists():
        wb = load_workbook(path)
        ws = wb.active
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "Checks"
        ws.freeze_panes = "A2"
    # Map columns by header name so files from older versions keep working:
    # missing headers are appended at the end, existing columns are reused.
    header = [c.value for c in ws[1]] if ws.max_row >= 1 and ws.cell(1, 1).value else []
    for h in HEADERS:
        if h not in header:
            header.append(h)
            col = len(header)
            c = ws.cell(1, col, h)
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="1F4E78")
            ws.column_dimensions[c.column_letter].width = WIDTHS.get(h, 11)

    ifd = session.ifd
    rc = root_cause(findings)
    lvl = overall(findings)
    all_text = "\n".join(f"[{f.level.upper()}] {t('stage.' + f.stage)}: "
                         f"{t('f.' + f.key + '.title', **f.params)}" for f in findings)
    sp = session.speed
    prev = session.previous
    values = {
        "Date/Time": session.started.strftime("%Y-%m-%d %H:%M"),
        "Machine": session.machine,
        "Device type": t("kind." + session.kind),
        "Laptop at": t("tap." + session.tap),
        "Expected IP": session.expected_ip,
        "Found IP": session.net.used_ip,
        "MAC": session.net.mac,
        "IFD model": ifd.model if ifd else "",
        "Firmware": ifd.firmware if ifd else "",
        "IFD station": f"{ifd.station:02X}" if ifd else "",
        "RS-485 baud": ifd.rs485_baud if ifd else "",
        "Data format": ifd.data_format if ifd else "",
        "Mode": ifd.mode if ifd else "",
        "PLC ID": session.plc_unit,
        "PLC result": session.plc.kind if session.plc else "",
        "Speed": f"{sp.total_ms:.0f} ms / {sp.total_regs} regs (timeout {sp.timeout_ms:.0f})" if sp else "",
        "Compared with": f"{t('tap.' + prev['tap'])} {prev['time']}" if prev else "",
        "Overall": lvl.upper(),
        "Main problem": t("f." + rc.key + ".title", **rc.params) if rc else "",
        "Fix at": t("f." + rc.key + ".where", **rc.params) if rc and has("f." + rc.key + ".where") else "",
        "What to do": t("f." + rc.key + ".fix", **rc.params) if rc and has("f." + rc.key + ".fix") else "",
        "Who fixes": t("owner." + rc.owner) if rc else "",
        "All findings": all_text,
        "Note": note,
    }
    r = ws.max_row + 1
    for h, v in values.items():
        c = ws.cell(r, header.index(h) + 1, v)
        c.alignment = Alignment(vertical="top", wrap_text=True)
    ws.cell(r, header.index("Overall") + 1).fill = PatternFill("solid", fgColor=FILLS.get(lvl, "FFFFFF"))
    wb.save(path)
    return path
