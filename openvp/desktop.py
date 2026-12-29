"""Standalone Desktop Launcher for VirtualQ (.exe entrypoint) with Dual HTTP + HTTPS."""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import multiprocessing
import os
import socket
import subprocess
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn

from openvp import __version__
from openvp.paths import get_data_dir, get_logs_dir
from openvp.server import app, get_all_lan_ips, get_lan_ip
from openvp.tls import ensure_self_signed_cert


def _find_free_port(start_port: int, exclude: set[int] | None = None) -> int:
    excl = exclude or set()
    excl_opt = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
    for p in range(start_port, start_port + 100):
        if p in excl:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.1)
            if probe.connect_ex(("127.0.0.1", p)) == 0:
                continue
        ok = True
        for host in ("127.0.0.1", "0.0.0.0"):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                if excl_opt is not None:
                    try:
                        s.setsockopt(socket.SOL_SOCKET, excl_opt, 1)
                    except OSError:
                        pass
                try:
                    s.bind((host, p))
                except OSError:
                    ok = False
                    break
        if ok:
            return p
    return start_port


def _launch_app_window(url: str) -> None:
    candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    ]
    for exe in candidates:
        if exe.exists():
            try:
                subprocess.Popen([str(exe), f"--app={url}", "--window-size=1500,920"])
                return
            except Exception:
                pass
    webbrowser.open(url)


def _disable_windows_quick_edit() -> None:
    """Prevent clicking the Windows console window from pausing VirtualQ.exe."""
    if os.name != "nt":
        return
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-10)
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            new_mode = (mode.value & ~0x0040) | 0x0080
            kernel32.SetConsoleMode(handle, new_mode)
    except Exception:
        pass


def main() -> None:
    multiprocessing.freeze_support()
    _disable_windows_quick_edit()
    if os.name == "nt":
        try:
            ctypes.windll.winmm.timeBeginPeriod(1)
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="VirtualQ Desktop Launcher")
    parser.add_argument("--port", type=int, default=8865)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    port = _find_free_port(args.port)
    https_port = _find_free_port(port + 1, exclude={port})
    os.environ["OPENVP_PORT"] = str(port)
    os.environ["OPENVP_HTTPS_PORT"] = str(https_port)
    lan_ip = get_lan_ip()
    all_ips = [x["ip"] for x in get_all_lan_ips()]
    cert_path, key_path = ensure_self_signed_cert(get_data_dir() / "certs", all_ips)

    log_file = get_logs_dir() / "virtualq.log"
    logging.basicConfig(
        filename=str(log_file),
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )

    print("============================================================")
    print(f"  VirtualQ v{__version__} - Free Virtual Production Suite")
    print("============================================================")
    print(f"  Control Room (PC):     http://127.0.0.1:{port}")
    print(f"  iPhone (HTTP):         http://{lan_ip}:{port}/companion")
    print(f"  iPhone (HTTPS Cam/IMU):https://{lan_ip}:{https_port}/companion")
    print(f"  Team Guide:            http://127.0.0.1:{port}/docs-guide")
    print("  UDP In:  FreeD=40001 | OpenTrackIO=55550 | FIZ=55552")
    print("  UDP Out: OpenTrackIO=55555 | FreeD=40000 | Blender=55556")
    print("============================================================")

    http_srv = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, log_config=None))
    https_srv = uvicorn.Server(
        uvicorn.Config(
            app,
            host="0.0.0.0",
            port=https_port,
            ssl_certfile=str(cert_path),
            ssl_keyfile=str(key_path),
            log_config=None,
        )
    )
    t_http = threading.Thread(target=http_srv.run, daemon=True)
    t_https = threading.Thread(target=https_srv.run, daemon=True)
    t_http.start()
    t_https.start()

    health_url = f"http://127.0.0.1:{port}/api/health"
    for _ in range(75):
        try:
            with urllib.request.urlopen(health_url, timeout=0.5) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    if data.get("app") == "VirtualQ":
                        break
        except Exception:
            time.sleep(0.2)

    if not args.headless and not args.no_browser:
        _launch_app_window(f"http://127.0.0.1:{port}")

    try:
        while t_http.is_alive():
            time.sleep(0.5)
    except KeyboardInterrupt:
        http_srv.should_exit = True
        https_srv.should_exit = True
        t_http.join(timeout=3.0)
        t_https.join(timeout=3.0)
    finally:
        if os.name == "nt":
            try:
                ctypes.windll.winmm.timeEndPeriod(1)
            except Exception:
                pass


if __name__ == "__main__":
    main()
