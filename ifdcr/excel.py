"""Append one row per check to IFDCR_results.xlsx (only when the user chooses Save)."""
from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment

from .diagnosis import Finding, overall, root_cause
from .i18n import t
from .paths import data_dir
from .session import Session

FILE_NAME = "IFDCR_results.xlsx"
HEADERS = ["Date/Time", "Machine", "Device type", "Expected IP", "Found IP", "MAC",
           "IFD model", "Firmware", "IFD station", "RS-485 baud", "Data format", "Mode",
           "PLC ID", "PLC result", "Overall", "Main problem", "Who fixes", "All findings",
           "Note"]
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
        ws.append(HEADERS)
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="1F4E78")
        ws.freeze_panes = "A2"
        widths = [17, 14, 12, 14, 14, 17, 10, 9, 10, 11, 11, 7, 7, 14, 9, 40, 12, 70, 25]
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = w

    ifd = session.ifd
    rc = root_cause(findings)
    lvl = overall(findings)
    all_text = "\n".join(f"[{f.level.upper()}] {t('stage.' + f.stage)}: "
                         f"{t('f.' + f.key + '.title', **f.params)}" for f in findings)
    row = [
        session.started.strftime("%Y-%m-%d %H:%M"),
        session.machine,
        t("kind." + session.kind),
        session.expected_ip,
        session.net.used_ip,
        session.net.mac,
        ifd.model if ifd else "",
        ifd.firmware if ifd else "",
        f"{ifd.station:02X}" if ifd else "",
        ifd.rs485_baud if ifd else "",
        ifd.data_format if ifd else "",
        ifd.mode if ifd else "",
        session.plc_unit,
        session.plc.kind if session.plc else "",
        lvl.upper(),
        t("f." + rc.key + ".title", **rc.params) if rc else "",
        t("owner." + rc.owner) if rc else "",
        all_text,
        note,
    ]
    ws.append(row)
    r = ws.max_row
    for c in ws[r]:
        c.alignment = Alignment(vertical="top", wrap_text=True)
    ws.cell(r, HEADERS.index("Overall") + 1).fill = PatternFill("solid", fgColor=FILLS.get(lvl, "FFFFFF"))
    wb.save(path)
    return path
