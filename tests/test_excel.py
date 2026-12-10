from openpyxl import Workbook, load_workbook

from ifdcr import delta, diagnosis, excel, modbus
from ifdcr.session import Session


def test_save_creates_and_migrates_old_header(tmp_path, monkeypatch):
    path = tmp_path / "IFDCR_results.xlsx"
    monkeypatch.setattr(excel, "results_path", lambda: path)
    # a file written by v0.1.0 (no "Laptop at" / "Speed" / "Compared with" columns)
    wb = Workbook()
    ws = wb.active
    ws.append(["Date/Time", "Machine", "Overall", "Note"])
    ws.append(["2026-12-10 10:00", "OLD", "PASS", ""])
    wb.save(path)

    s = Session(machine="D22-M03")
    s.net.ran, s.net.adapter_up, s.net.used_ip, s.net.ping_expected = True, True, "10.0.0.5", True
    s.expected_ip = "10.0.0.5"
    s.plc = delta.PlcProbe(delta.PLC_OK, 2, 0x1000, modbus.ReadResult(modbus.OK, [1]))
    s.speed = delta.SpeedResult(100, 50, 250, 2, 500, 3000)
    excel.save(s, diagnosis.diagnose(s), "bench test")

    ws = load_workbook(path).active
    header = [c.value for c in ws[1]]
    assert header[:4] == ["Date/Time", "Machine", "Overall", "Note"]
    for h in ("Laptop at", "Speed", "Compared with", "All findings"):
        assert h in header
    row = {h: ws.cell(3, i + 1).value for i, h in enumerate(header)}
    assert row["Machine"] == "D22-M03" and row["Note"] == "bench test"
    assert row["Speed"].startswith("500 ms / 100 regs")
    assert ws.cell(2, 2).value == "OLD"
