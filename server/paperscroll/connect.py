"""Which addresses a phone can use to reach this server, and the pairing link shown as a QR code.

Nothing here is specific to one machine: the LAN address is taken from the outgoing network interface, and
Tailscale (if installed and signed in) is asked for this computer's tailnet address and name. The phone app is
given all of them and uses whichever answers (LAN at home, Tailscale elsewhere)."""
from __future__ import annotations

import json
import re
import logging
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

from . import auth, config

log = logging.getLogger("paperscroll.connect")
SERVE_PORT = 8766   # tailscale serve forwards this tailnet port to the local server


def _tailscale() -> str | None:
    exe = shutil.which("tailscale")
    if not exe and sys.platform == "win32":
        p = Path(r"C:\Program Files\Tailscale\tailscale.exe")
        exe = str(p) if p.exists() else None
    if not exe and sys.platform == "darwin":
        p = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
        exe = str(p) if p.exists() else None
    return exe


def _run(args: list[str], timeout: float = 4) -> str:
    try:
        flags = 0x08000000 if sys.platform == "win32" else 0   # CREATE_NO_WINDOW: no console flash under pythonw
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, creationflags=flags).stdout
    except Exception:
        return ""


def _open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.8):
            return True
    except OSError:
        return False


VIRTUAL = re.compile(r"vethernet|hyper-v|wsl|vmware|virtualbox|vbox|docker|tap|tun|wintun|clash|meta|mihomo|"
                     r"v2ray|sing-?box|wireguard|zerotier|tailscale|loopback|bluetooth|utun|bridge|virbr|br-", re.I)


WIRELESS = re.compile(r"wi-?fi|wireless|wlan|802\.11|airport|^wl", re.I)


def _private(ip: str) -> bool:
    a, b = (int(x) for x in ip.split(".")[:2])
    return a == 10 or (a == 192 and b == 168) or (a == 172 and 16 <= b <= 31)


def lan_ips() -> list[str]:
    """Addresses a phone on the same Wi-Fi can use: private IPv4s of real network adapters, best first. Proxy
    tools in TUN mode (Clash & co., 198.18.x.x), VPNs, Tailscale (100.x), WSL / Hyper-V / VM adapters are skipped,
    because the default route often points at them and a phone cannot reach those addresses."""
    found: list[tuple[int, str]] = []
    try:
        import ifaddr
        for ad in ifaddr.get_adapters():
            name = f"{ad.nice_name} {ad.name}"
            for ip in ad.ips:
                if not isinstance(ip.ip, str) or not _private(ip.ip):
                    continue
                rank = 0 if WIRELESS.search(name) else 2          # phones are on Wi-Fi: its adapter first
                rank += 0 if ip.ip.startswith("192.168.") else 1
                if ip.ip.startswith("192.168.137."):              # Windows "mobile hotspot" / ICS host address
                    rank += 4
                found.append((rank + (10 if VIRTUAL.search(name) else 0), ip.ip))
    except Exception:
        pass
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:   # the outgoing interface, if it is a real private address (no packet is sent)
        s.connect(("192.0.2.1", 9))
        ip = s.getsockname()[0]
        if _private(ip) and ip not in [x for _, x in found]:
            found.append((5, ip))
    except OSError:
        pass
    finally:
        s.close()
    found.sort()
    real = [ip for r, ip in found if r < 10]
    return list(dict.fromkeys(real or [ip for _, ip in found]))


def lan_ip() -> str | None:
    ips = lan_ips()
    return ips[0] if ips else None


def tailscale_info() -> dict:
    """{'exe', 'ip', 'name', 'state', 'auth_url'}; ip is None when Tailscale is missing, stopped or signed out.
    state is Tailscale's BackendState: Running, NeedsLogin, NeedsMachineAuth, Stopped, Starting, NoState."""
    exe = _tailscale()
    ip, name, state, auth = None, None, None, None
    if exe:
        try:
            st = json.loads(_run([exe, "status", "--json"]) or "{}")
            name = (st.get("Self") or {}).get("DNSName", "").rstrip(".") or None
            state = st.get("BackendState")
            auth = st.get("AuthURL") or None
            ips = [x for x in (st.get("TailscaleIPs") or (st.get("Self") or {}).get("TailscaleIPs") or []) if "." in x]
            ip = ips[0] if ips and state == "Running" else None
        except ValueError:
            pass
        if not ip and state in (None, "Running"):
            ip = (_run([exe, "ip", "-4"]).split() or [None])[0]
    return {"exe": exe, "ip": ip, "name": name, "state": state, "auth_url": auth}


def tailscale_login() -> dict:
    """Desktop app only: start `tailscale up` and return the sign-in link (opened in the browser by the caller)."""
    import threading
    import time
    exe = _tailscale()
    if not exe:
        return {"ok": False, "error": "这台电脑还没装 Tailscale"}
    info = tailscale_info()
    if info["ip"]:
        return {"ok": True, "already": True}
    flags = 0x08000000 if sys.platform == "win32" else 0
    try:
        proc = subprocess.Popen([exe, "up"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                creationflags=flags)
    except OSError as ex:
        return {"ok": False, "error": f"启动 tailscale 失败：{ex}"}
    found: dict = {}

    def read():
        for line in proc.stdout:   # "To authenticate, visit:\n\n\thttps://login.tailscale.com/a/…"
            m = re.search(r"https://\S+", line)
            if m and "url" not in found:
                found["url"] = m.group(0)
            found.setdefault("out", []).append(line.strip())
    threading.Thread(target=read, daemon=True).start()
    for _ in range(40):            # up to 20 s for the link (or for an already-authorised machine to come up)
        time.sleep(0.5)
        if found.get("url"):
            return {"ok": True, "url": found["url"]}
        st = tailscale_info()
        if st["auth_url"]:
            return {"ok": True, "url": st["auth_url"]}
        if st["ip"]:
            return {"ok": True, "already": True}
        if proc.poll() is not None and proc.returncode:
            out = " ".join(found.get("out", []))[-300:]
            hint = " 在 Linux 上可能需要先运行：sudo tailscale set --operator=$USER" if "access denied" in out.lower() else ""
            return {"ok": False, "error": f"tailscale up 失败：{out}{hint}"}
    return {"ok": False, "error": "等了 20 秒没有拿到登录链接，请打开 Tailscale 应用手动登录"}


def serve_target(exe: str | None = None) -> str | None:
    """Where `tailscale serve` forwards tailnet port 8766 (e.g. '127.0.0.1:8765'), or None."""
    exe = exe or _tailscale()
    if not exe:
        return None
    try:
        st = json.loads(_run([exe, "serve", "status", "--json"]) or "{}")
        return ((st.get("TCP") or {}).get(str(SERVE_PORT)) or {}).get("TCPForward")
    except ValueError:
        return None


def _serves_us(exe: str | None, port: int) -> bool:
    t = serve_target(exe) or ""
    return t.rsplit(":", 1)[-1] == str(port) and t.split(":")[0] in ("127.0.0.1", "localhost")


def auto_tailscale() -> str:
    """Desktop app: make the server reachable over Tailscale without the user typing a command."""
    port = int(config.load().get("port", 8765))
    ts = tailscale_info()
    if not ts["ip"]:
        return "no tailscale"
    if _serves_us(ts["exe"], port):
        return "already"
    tgt = serve_target(ts["exe"]) or ""
    host_, _, tport = tgt.rpartition(":")
    if tgt and host_ in ("127.0.0.1", "localhost") and tport.isdigit() and not _open("127.0.0.1", int(tport)):
        # forwarded to a local port where nothing runs any more (an old PaperScroll): take it over
        log.info("tailscale serve %s pointed at %s, which is not running; switching it to %s", SERVE_PORT, tgt, port)
        _run([ts["exe"], "serve", f"--tcp={SERVE_PORT}", "off"], timeout=15)
    if serve_target(ts["exe"]):   # port 8766 is forwarded somewhere else: the user set that up, leave it
        log.info("tailscale serve %s already forwards to %s; not changed", SERVE_PORT, serve_target(ts["exe"]))
        return "taken"
    try:
        flags = 0x08000000 if sys.platform == "win32" else 0
        r = subprocess.run([ts["exe"], "serve", "--bg", f"--tcp={SERVE_PORT}", f"tcp://127.0.0.1:{port}"],
                           capture_output=True, text=True, timeout=20, creationflags=flags)
        out = (r.stdout + r.stderr).strip()
    except Exception as ex:
        out = repr(ex)
    ok = _serves_us(ts["exe"], port)
    log.info("tailscale serve on %s: %s %s", SERVE_PORT, "ok" if ok else "failed", out[:300])
    global LAST_SERVE_ERROR
    LAST_SERVE_ERROR = None if ok else out[:400]
    return "started" if ok else "failed"


LAST_SERVE_ERROR: str | None = None


def _forward_in_use(exe: str | None) -> bool:
    """Port 8766 is forwarded to something that is actually running (not a stale forward we may take over)."""
    tgt = serve_target(exe) or ""
    host_, _, tport = tgt.rpartition(":")
    if not tgt:
        return False
    if host_ in ("127.0.0.1", "localhost") and tport.isdigit():
        return _open("127.0.0.1", int(tport))
    return True


def computer_name() -> str:
    return socket.gethostname() or "PaperScroll"


_HTTPS_OK: dict = {"name": None, "at": 0.0, "ok": False}


def _https_ok(name: str) -> bool:
    """Whether https://<name> really leads to this server. A TCP connection to port 443 succeeds as soon as Tailscale
    runs (it listens there even with nothing behind it), so ask for /api/ping over TLS. A "no" costs a timeout, so it
    is kept for ten minutes; a "yes" for one."""
    import time
    if _HTTPS_OK["name"] == name and time.time() - _HTTPS_OK["at"] < (60 if _HTTPS_OK["ok"] else 600):
        return _HTTPS_OK["ok"]
    try:
        import httpx
        r = httpx.get(f"https://{name}/api/ping", timeout=6)
        ok = r.status_code == 200 and r.json().get("app") == "paperscroll"
    except Exception:
        ok = False
    _HTTPS_OK.update(name=name, at=time.time(), ok=ok)
    return ok


def _pair_link(targets: list[str], name: str) -> str:
    return (f"{targets[0]}/pair?t={quote(auth.token())}&a={quote(','.join(targets), safe='')}"
            f"&n={quote(name)}")


def addresses() -> dict:
    cfg = config.load()
    port = int(cfg.get("port", 8765))
    on_lan = cfg.get("host") in ("0.0.0.0", "::")
    shown: list[dict] = []     # listed on the settings page
    targets: list[str] = []    # handed to the phone app, tried in this order
    lan = [f"http://{ip}:{port}" for ip in lan_ips()[:3]] if on_lan else []   # Wi-Fi and cable: several
    if lan:
        shown.append({"url": lan[0], "how": "同一 Wi-Fi（局域网）"})
        targets += lan
    ts = tailscale_info()
    serving = bool(ts["ip"]) and _serves_us(ts["exe"], port)
    ts_targets: list[str] = []
    if ts["ip"]:
        if serving:
            shown.append({"url": f"http://{ts['ip']}:{SERVE_PORT}", "how": "Tailscale（不在同一 Wi-Fi 时用）"})
            ts_targets.append(f"http://{ts['ip']}:{SERVE_PORT}")
        elif not on_lan and not serve_target(ts["exe"]):
            shown.append({"url": f"http://{ts['ip']}:{SERVE_PORT}", "how": "Tailscale：还没转发，见下方命令",
                          "todo": f"tailscale serve --bg --tcp={SERVE_PORT} tcp://127.0.0.1:{port}"})
        if on_lan:
            ts_targets.append(f"http://{ts['ip']}:{port}")   # direct, if the firewall lets it through
        if ts["name"] and _https_ok(ts["name"]):
            shown.append({"url": f"https://{ts['name']}", "how": "Tailscale HTTPS（iPhone 推荐）"})
            ts_targets.append(f"https://{ts['name']}")
    targets += ts_targets
    targets = list(dict.fromkeys(targets))
    name = computer_name()
    # One pairing link per way in. A camera opens only the address a link starts with, and the fallback list (a=) is
    # only tried by the Android app: so an iPhone needs a link that starts with the Tailscale address when the
    # Wi-Fi is one that keeps devices apart (campuses, offices) or the phone is away.
    pair_urls: list[dict] = []
    for first, how in ((lan, "同一 Wi-Fi"), (ts_targets[:1], "Tailscale")):
        if first:
            pair_urls.append({"url": _pair_link(first + [t for t in ts_targets if t not in first], name), "how": how})
    return {"addresses": shown, "targets": targets, "pair_urls": pair_urls,
            "pair_url": pair_urls[0]["url"] if pair_urls else None, "name": name,
            "pair": auth.pair_code(), "tailscale": bool(ts["exe"]), "tailscale_on": bool(ts["ip"]),
            "tailscale_state": ts.get("state"), "tailscale_serving": serving,
            "tailscale_taken": bool(ts["ip"]) and not serving and _forward_in_use(ts["exe"]),
            "tailscale_error": LAST_SERVE_ERROR, "os": sys.platform,
            "host": cfg.get("host"), "port": port}
