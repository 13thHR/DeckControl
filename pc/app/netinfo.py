"""Network helpers: find the LAN address a phone would dial.

The PC controller listens on 0.0.0.0, so the address the Android app needs is
the machine's *physical* LAN IPv4 (Ethernet / Wi-Fi).

The obvious way to find it -- "connecting" a UDP socket to 8.8.8.8 and reading
back the source address -- returns whichever interface owns the **default
route**.  With a VPN active that is the tunnel adapter (e.g. a 172.x Wintun/TAP
address), which a phone on the local network can never reach -- even though the
VPN's local-network passthrough keeps real LAN traffic on the physical card.
So instead of asking "which interface reaches the internet", we ask Windows
which adapters are physical, Up, and hold a real (non-APIPA) IPv4, and prefer
those.  The physical LAN address is stable across VPN on/off toggles; only the
default-route address moves.

The detection shells out to PowerShell (~1 s), so it runs in a daemon thread
and the result is cached; ``lan_ip`` itself never blocks and falls back to the
UDP trick until (unless) detection produces an address.
"""
from __future__ import annotations

import re
import socket
import subprocess
import threading
import time
from typing import Callable, List, Optional, Tuple

# --------------------------------------------------------------------------
# physical-LAN detection (PowerShell, cached, refreshed in the background)
# --------------------------------------------------------------------------

# Adapters whose description / connection name marks them as a tunnel or
# virtual adapter rather than a physical NIC.  Matched case-insensitively.
_VIRTUAL_RE = re.compile(
    r"tunnel|tap|wintun|vpn|wireguard|openvpn|softether|pseudo|loopback|"
    r"bluetooth|isatap|6to4|teredo|wan miniport|directadapt|virtual",
    re.IGNORECASE,
)

_PS_QUERY = (
    "Get-NetAdapter | Where-Object Status -eq 'Up' | ForEach-Object { "
    "$a = $_; "
    "Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 "
    "-ErrorAction SilentlyContinue | "
    "Where-Object { $_.IPAddress -notlike '169.254.*' } | "
    "ForEach-Object { '{0}|{1}|{2}' -f $_.IPAddress, "
    "$a.InterfaceDescription, $a.Name } }"
)

_cache_lock = threading.Lock()
_cache = {"ip": "", "ts": 0.0}
_refreshing = False
_change_cb: Optional[Callable[[str], None]] = None
_REDETECT_COOLDOWN = 30.0  # min seconds between re-detections when none found


def set_change_callback(cb: Optional[Callable[[str], None]]) -> None:
    """Register ``cb(ip)``; invoked from the detection thread on change."""
    global _change_cb
    _change_cb = cb


def _query_physical_ips() -> List[Tuple[str, str, str]]:
    """``[(ip, description, name), ...]`` for Up adapters with a real IPv4."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    r = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_QUERY],
        capture_output=True, text=True, timeout=20, creationflags=flags,
    )
    rows: List[Tuple[str, str, str]] = []
    for line in (r.stdout or "").splitlines():
        line = line.strip()
        if "|" not in line:
            continue
        parts = line.split("|", 2)
        if len(parts) == 3 and parts[0]:
            rows.append((parts[0], parts[1], parts[2]))
    return rows


def _pick_physical(rows: List[Tuple[str, str, str]]) -> str:
    """First Up, real, non-virtual IPv4 (wired adapters sort first)."""
    for ip, desc, name in rows:
        if ip.startswith("169.254.") or ip.startswith("127."):
            continue
        if _VIRTUAL_RE.search(desc or "") or _VIRTUAL_RE.search(name or ""):
            continue
        return ip
    return ""


def _refresh() -> None:
    global _refreshing
    with _cache_lock:
        old_ip = _cache["ip"]
    try:
        new_ip = _pick_physical(_query_physical_ips())
    except Exception:  # noqa: BLE001 - keep the previous cache on failure
        new_ip = None
    if new_ip is not None:
        with _cache_lock:
            _cache["ip"] = new_ip
            _cache["ts"] = time.time()
        if new_ip != old_ip and _change_cb is not None:
            try:
                _change_cb(new_ip)
            except Exception:  # noqa: BLE001
                pass
    _refreshing = False


def _start_refresh() -> None:
    global _refreshing
    with _cache_lock:
        if _refreshing:
            return
        _refreshing = True
    threading.Thread(target=_refresh, daemon=True).start()


def _ip_present(ip: str) -> bool:
    """Cheap (~1 ms) check: is ``ip`` still one of this machine's active IPv4s?

    Used to decide whether the cached physical address is still valid without
    spending a PowerShell query.  ``getaddrinfo`` only reports addresses on
    live interfaces, so a vanished address means the network changed.
    """
    if not ip:
        return False
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return True  # can't tell -> treat as present, avoid needless re-detect
    return ip in {info[4][0] for info in infos}


def physical_lan_ip() -> str:
    """Cached physical LAN IP.

    Returns the cached address while it is still an active IPv4 on this
    machine (a ~1 ms check), so a stable network costs no PowerShell queries
    and VPN on/off never changes it.  Re-detects in the background when the
    cached address disappears (network change) or nothing has been found yet.
    """
    with _cache_lock:
        ip, ts = _cache["ip"], _cache["ts"]
    if ip:
        if _ip_present(ip):
            return ip
        # cached address vanished -> network changed; re-detect below
    elif time.time() - ts < _REDETECT_COOLDOWN:
        # nothing detected recently; don't re-run the query every tick
        return ""
    _start_refresh()
    return ip


# --------------------------------------------------------------------------
# public helpers
# --------------------------------------------------------------------------

def lan_ip() -> str:
    """Best-effort primary LAN IPv4 the phone should dial, or ``""``."""
    phys = physical_lan_ip()
    if phys:
        return phys
    # Fallback: UDP connect trick -- no packet leaves the machine.  Correct
    # when no VPN owns the default route; used until detection resolves.
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        finally:
            s.close()
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return ""


def all_lan_ips() -> List[str]:
    """Every non-loopback IPv4 of this machine (useful with several NICs)."""
    out: List[str] = []
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        infos = []
    for info in infos:
        ip = info[4][0]
        if ip and not ip.startswith("127.") and ip not in out:
            out.append(ip)
    primary = lan_ip()
    if primary and primary not in out:
        out.insert(0, primary)
    return out