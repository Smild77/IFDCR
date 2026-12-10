"""Network helpers: laptop adapters, ping, port check, subnet sweep, temporary IP."""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import psutil

from .paths import data_dir

log = logging.getLogger(__name__)
IS_WIN = sys.platform.startswith("win")
_NO_WINDOW = 0x08000000 if IS_WIN else 0  # CREATE_NO_WINDOW

FACTORY_IP = "192.168.1.5"            # Delta IFD9506/9507 default
FACTORY_MASK = "255.255.255.0"
VIRTUAL_HINTS = ("virtual", "vmware", "vbox", "hyper-v", "vethernet", "loopback",
                 "bluetooth", "wi-fi", "wifi", "wireless", "wlan", "tailscale",
                 "zerotier", "vpn", "tap", "tun", "docker", "wsl")


@dataclass
class Adapter:
    name: str
    is_up: bool
    speed_mbps: int
    ipv4: list[tuple[str, str]] = field(default_factory=list)  # (ip, netmask)

    @property
    def looks_wired(self) -> bool:
        n = self.name.lower()
        return not any(h in n for h in VIRTUAL_HINTS)

    def in_subnet_of(self, ip: str) -> bool:
        try:
            target = ipaddress.IPv4Address(ip)
        except ValueError:
            return False
        for addr, mask in self.ipv4:
            try:
                if target in ipaddress.IPv4Network(f"{addr}/{mask}", strict=False):
                    return True
            except ValueError:
                continue
        return False

    def label(self) -> str:
        ips = ", ".join(a for a, _ in self.ipv4) or "-"
        state = f"UP {self.speed_mbps}Mbps" if self.is_up else "DOWN"
        return f"{self.name}  [{state}]  {ips}"


def list_adapters() -> list[Adapter]:
    stats = psutil.net_if_stats()
    addrs = psutil.net_if_addrs()
    out = []
    for name, st in stats.items():
        v4 = [(a.address, a.netmask or "255.255.255.0")
              for a in addrs.get(name, []) if a.family == socket.AF_INET]
        out.append(Adapter(name, bool(st.isup), int(st.speed or 0), v4))
    # wired first, then up first
    out.sort(key=lambda a: (not a.looks_wired, not a.is_up, a.name))
    return out


def get_adapter(name: str) -> Adapter | None:
    for a in list_adapters():
        if a.name == name:
            return a
    return None


def valid_ip(ip: str) -> bool:
    try:
        ipaddress.IPv4Address(ip.strip())
        return True
    except ValueError:
        return False


def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, timeout=timeout,
                          creationflags=_NO_WINDOW)


def ping(ip: str, timeout_ms: int = 800) -> bool:
    if IS_WIN:
        cmd = ["ping", "-n", "1", "-w", str(timeout_ms), ip]
    else:
        cmd = ["ping", "-c", "1", "-W", str(max(1, timeout_ms // 1000)), ip]
    try:
        r = _run(cmd, timeout=timeout_ms / 1000 + 3)
    except (subprocess.TimeoutExpired, OSError) as e:
        log.debug("ping %s error %s", ip, e)
        return False
    out = r.stdout.decode(errors="ignore")
    # Windows returns 0 for "Destination host unreachable"; a real reply has TTL=
    ok = "TTL=" in out.upper() if IS_WIN else r.returncode == 0
    log.debug("ping %s -> %s", ip, ok)
    return ok


def port_open(ip: str, port: int = 502, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def sweep(network_cidr: str, workers: int = 64, progress=None) -> list[str]:
    """Ping every host of a subnet (e.g. 192.168.1.0/24). Returns responders."""
    net = ipaddress.IPv4Network(network_cidr, strict=False)
    hosts = [str(h) for h in net.hosts()]
    found: list[str] = []
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for ip, ok in zip(hosts, ex.map(lambda h: ping(h, 500), hosts)):
            done += 1
            if ok:
                found.append(ip)
            if progress and done % 16 == 0:
                progress(done, len(hosts))
    return found


_ARP_RE = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3})\s+([0-9a-fA-F]{2}(?:[-:][0-9a-fA-F]{2}){5})")


def arp_table() -> dict[str, str]:
    try:
        r = _run(["arp", "-a"], timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    return {ip: mac.replace("-", ":").lower()
            for ip, mac in _ARP_RE.findall(r.stdout.decode(errors="ignore"))}


def pick_temp_ip(target_ip: str, mask: str = "255.255.255.0") -> str:
    """A free-looking address in the target's subnet for the laptop."""
    net = ipaddress.IPv4Network(f"{target_ip}/{mask}", strict=False)
    hosts = list(net.hosts())
    for cand in (hosts[-4], hosts[-5], hosts[-6]):  # e.g. .250, .249, .248
        if str(cand) != target_ip:
            return str(cand)
    return str(hosts[-2])


# ------------------------------------------------- temporary laptop IP (Windows)
# Windows will not add a second IP to a DHCP adapter, so the flow is:
#   static adapter -> "add address", later "delete address"
#   DHCP adapter   -> "set address static", later "set address dhcp"
# What we changed is written to a small file so it can be undone even after a crash.

_STATE_FILE = "temp_ip_state.json"


def _state_path():
    return data_dir() / _STATE_FILE


def pending_restore() -> dict | None:
    p = _state_path()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return None


def adapter_uses_dhcp(name: str) -> bool | None:
    if not IS_WIN:
        return None
    ps = (f"(Get-NetIPInterface -InterfaceAlias '{name}' -AddressFamily IPv4).Dhcp")
    try:
        r = _run(["powershell", "-NoProfile", "-Command", ps], timeout=10)
        out = r.stdout.decode(errors="ignore").strip().lower()
        if out.startswith("enabled"):
            return True
        if out.startswith("disabled"):
            return False
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def _run_elevated(args: str) -> int:
    """Run netsh with a UAC prompt and wait. Returns exit code (or -1)."""
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong),
                    ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
                    ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int),
                    ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE),
                    ("hProcess", wintypes.HANDLE)]

    info = SHELLEXECUTEINFO()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040  # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = "runas"
    info.lpFile = "netsh"
    info.lpParameters = args
    info.nShow = 0
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):
        return -1  # user pressed "No" on the UAC prompt, or it failed
    ctypes.windll.kernel32.WaitForSingleObject(info.hProcess, 30000)
    code = wintypes.DWORD()
    ctypes.windll.kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(info.hProcess)
    return int(code.value)


def add_temp_ip(adapter: Adapter, ip: str, mask: str = "255.255.255.0") -> tuple[bool, str]:
    if not IS_WIN:
        return False, "only supported on Windows"
    dhcp = adapter_uses_dhcp(adapter.name)
    name = adapter.name.replace('"', "")
    if dhcp:
        args = f'interface ipv4 set address name="{name}" source=static address={ip} mask={mask}'
        state = {"adapter": name, "mode": "dhcp_to_static", "ip": ip}
    else:
        args = f'interface ipv4 add address name="{name}" address={ip} mask={mask}'
        state = {"adapter": name, "mode": "added", "ip": ip}
    log.info("temp ip: netsh %s (dhcp=%s)", args, dhcp)
    code = _run_elevated(args)
    if code != 0:
        return False, f"netsh exit code {code}"
    _state_path().write_text(json.dumps(state), encoding="utf-8")
    return True, args


def restore_ip() -> tuple[bool, str]:
    state = pending_restore()
    if not state:
        return True, "nothing to restore"
    if not IS_WIN:
        return False, "only supported on Windows"
    name = state["adapter"]
    if state["mode"] == "dhcp_to_static":
        args = f'interface ipv4 set address name="{name}" source=dhcp'
    else:
        args = f'interface ipv4 delete address name="{name}" address={state["ip"]}'
    log.info("restore ip: netsh %s", args)
    code = _run_elevated(args)
    if code != 0:
        return False, f"netsh exit code {code}"
    _state_path().unlink(missing_ok=True)
    return True, args
