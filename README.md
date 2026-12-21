# IFDCR

Field diagnostic tool for **Delta IFD9506 / IFD9507** RS-485 ↔ Ethernet gateways and **Delta PLCs**.
Plug a laptop into the box, follow 5 steps, and get a clear answer: *what is broken, and who has to fix it* (vendor / IT / on site / hardware).

**ภาษาไทยอยู่ด้านล่าง** · English · 中文 in the app

> **Read-only.** IFDCR only sends Modbus function 03/04 (read). It never writes to the IFD or the PLC.

## Download

Go to **[Releases → latest](https://github.com/Smild77/IFDCR/releases/tag/latest)** and download `IFDCR.exe` (Windows 10/11, no install needed).
Windows SmartScreen may warn because the file is not signed: *More info → Run anyway*.

## What it checks

```
PLC ──RS-485── IFD9506/9507 ──LAN── laptop        (or: PLC with LAN ──LAN── laptop)
```

| Step | What happens |
|---|---|
| 1. Setup | Machine name, the IP it *should* have (optional), PLC station ID, laptop LAN port |
| 2. Front panel | Pick the LED states, the 2-digit display code and the rotary switches → instant meaning (e.g. *RS485 LED steady = D+/D- swapped*) |
| 3. Network | Laptop link, ping expected IP, then factory IP `192.168.1.5`, subnet search, Modbus TCP port. Can give the laptop a temporary IP (and restore it) |
| 4. Device check | Reads the IFD's own settings (model, firmware, station, baud, format, ASCII/RTU, error code), then asks the PLC for one register **through** the IFD. If the PLC does not answer, it tells you which knob position to try next |
| 5. Summary | Main problem + who fixes it. **Save to Excel** (`IFDCR_results.xlsx`, one row per check) or **Don't save**. Copy as text for LINE/e-mail |

Since v0.3 every problem says **where to fix it** (*Fix at*: e.g. "BAUDRATE switch on the IFD front", "IFD terminals 3 / 2", "DCISoft → IP Filter") and **what to do**. Switch position 0 on SLAVE ADDRESS / BAUDRATE is not in Delta's tables, so it is shown as a warning and the device check reports the value the box really uses.

Also in v0.2:

- **Speed test** — settings can match and the system still gets nothing, because at a low baud rate one poll of many registers takes longer than the system timeout. After the PLC answers, IFDCR reads blocks of registers, estimates the time for the number of registers the system reads (default 100) and compares it with the system timeout (default 3 s). If too slow it says which baud rate is enough (e.g. *9600 → 38400, BAUDRATE knob A*).
- **Check from the switch side** — first check directly at the box; then *Check again from the switch side*. "Works at the box, fails from the switch" → network problem for IT (port, VLAN, firewall, IP conflict). From the switch only the system's IP is tested: no temporary IP, no subnet search, no factory-IP guessing.
- **IP Filter hint** — the IFD can reject IPs outside its IP Filter list; when ping works but Modbus TCP does not, or when everything passes but the system still has no data, IFDCR points at it.
- 115200 is now the second baud rate suggested (after 9600).

Optional **USB-485 scanner** (Tools menu): connect the PLC's RS-485 wires to a USB-RS485 adapter and it finds the PLC's baud / format / mode / ID automatically.

PLCs with a built-in LAN port are supported too; the tool detects an IFD box by itself (model code `0x0200` = IFD9506, `0x0201` = IFD9507).

## Confirmed on the bench (IFD9506 V2.06 + AS320T, 21 Dec 2026)

1. Modbus TCP port **502**
2. The IFD answers its *own* registers on the unit ID equal to its address switch (0x11 → unit 17)
3. BR4 / BR5 decode matches the front switches (format 7 = 8E1, 6 = 7E1; baud follows the BAUDRATE switch)
4. Switch changes take effect **immediately**, no power cycle
5. After a factory reset (hold RESET 2 s, display shows F0) the box needs one power cycle before the IP really becomes 192.168.1.5
6. A wrong data format gives the same 0x0B "no answer" as a wrong baud rate, so the helper changes the format first (ASCII → 7E1)
7. BR9 can keep F1 (booting) for the whole session, so F0/F1 read from the box are not shown

## Files it creates (next to the exe)

- `IFDCR_results.xlsx` — only when you press *Save to Excel*
- `logs/ifdcr_YYYYMMDD.log` — detailed log with every Modbus request/reply (send this when reporting a problem)
- `temp_ip_state.json` — only while a temporary laptop IP is active (so it can always be restored)

Results and logs are ignored by git and never uploaded.

## Development

```bash
pip install -r requirements.txt pytest
python run.py               # start the app
python -m pytest -q tests   # tests use a simulated IFD gateway and PLCs
```

Every push to `main` runs the tests on Windows, builds `IFDCR.exe` with PyInstaller and refreshes the `latest` release. Tag `v1.0.0` to publish a versioned release.

```
ifdcr/
  modbus.py     read-only Modbus TCP / RTU / ASCII (no write function codes exist)
  delta.py      IFD9506/9507 registers, switch tables, PLC probing, next-setting suggestions
  net.py        adapters, ping, port check, subnet search, temporary laptop IP (Windows netsh + UAC)
  diagnosis.py  facts → findings (pass/info/warn/fail, who fixes) — pure logic
  usb485.py     optional serial scanner
  gui.py        tkinter wizard
  excel.py      results file
  locales/      en.json, th.json, zh.json
```

Sources: Delta IFD9506 / IFD9507 instruction sheets and application manuals.

---

## ภาษาไทย

**IFDCR** คือเครื่องมือเช็คหน้างานสำหรับกล่อง **Delta IFD9506 / IFD9507** และ **PLC ของ Delta** เสียบโน้ตบุ๊กเข้ากล่อง ทำตาม 5 ขั้นตอน แล้วได้คำตอบว่า **พังตรงไหน และใครต้องแก้** (vendor / IT / หน้างาน / ฮาร์ดแวร์)

> **อ่านอย่างเดียว** ใช้แค่ Modbus function 03/04 ไม่เขียนค่าใดๆ ลง IFD หรือ PLC

### ดาวน์โหลด
เข้า **[Releases → latest](https://github.com/Smild77/IFDCR/releases/tag/latest)** แล้วโหลด `IFDCR.exe` (Windows 10/11 ไม่ต้องติดตั้ง) ถ้า Windows เตือน ให้กด *More info → Run anyway*

### วิธีใช้หน้างาน
1. ถอดสาย LAN ที่เสียบกล่อง IFD อยู่ แล้วเสียบสายจากโน้ตบุ๊กแทน (สาย RS-485 ไม่ต้องแตะ)
2. เปิดโปรแกรม กรอกชื่อเครื่อง, IP ที่ควรเป็น (ไม่รู้เว้นว่างได้) และ PLC ID
3. ดูหน้ากล่อง: เลือกสถานะไฟ, รหัสบนจอ และค่าปุ่มหมุน โปรแกรมแปลความหมายให้ทันที
4. กดเช็ค network → กดเช็คอุปกรณ์ ถ้า PLC ไม่ตอบ โปรแกรมจะบอกว่าให้หมุนปุ่มไปค่าไหนต่อ ถ้า PLC ตอบแล้ว จะทดสอบความเร็วต่อให้เอง (ค่าตรงกันแต่ช้าเกิน timeout ของระบบก็จะบอก)
   - ถ้าเสียบตรงผ่าน แต่ระบบยังไม่มีข้อมูล ให้กด **เช็คซ้ำจากฝั่ง switch** แล้วเสียบโน้ตบุ๊กที่ switch โปรแกรมจะเทียบผลให้ว่าเป็นปัญหา network (IT) หรือไม่
5. ดูสรุปผล แล้วเลือก **บันทึกลง Excel** หรือ **ไม่บันทึก** และกดคัดลอกเป็นข้อความไปส่งใน LINE ได้
6. เสร็จแล้วเสียบสาย LAN เดิมคืน (ถ้าตั้ง IP ชั่วคราวให้โน้ตบุ๊กไว้ โปรแกรมจะถามให้คืนค่าก่อนปิด)

### เมื่อเจอปัญหา
ส่งไฟล์ log มา (เมนู เครื่องมือ → เปิดโฟลเดอร์ log) พร้อมรูปหน้าจอ
