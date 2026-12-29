"""Standalone Single-File Windows GUI Installer for VirtualQ."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
import zipfile

try:
    from openvp import __version__ as _APP_VERSION
except Exception:
    _APP_VERSION = "1.0.1"


def _get_payload_zip() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    p = base / "payload" / "VirtualQ-portable.zip"
    if not p.exists():
        raise FileNotFoundError(f"Embedded payload not found: {p}")
    return p


def _create_shortcut(lnk_path: Path, target_exe: Path, icon_path: Path) -> None:
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        f'$ws = New-Object -ComObject WScript.Shell; '
        f'$s = $ws.CreateShortcut("{lnk_path}"); '
        f'$s.TargetPath = "{target_exe}"; '
        f'$s.WorkingDirectory = "{target_exe.parent}"; '
        f'$s.IconLocation = "{icon_path}"; '
        f'$s.Save()'
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False, creationflags=0x08000000)


def perform_install(
    target_dir: Path,
    github_repo: str = "",
    make_desktop_shortcut: bool = True,
    make_start_shortcut: bool = True,
    run_firewall: bool = True,
    launch_after: bool = False,
    progress_cb=None,
) -> None:
    zip_path = _get_payload_zip()
    subprocess.run(
        ["taskkill", "/F", "/IM", "VirtualQ.exe"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
        creationflags=0x08000000,
    )
    time.sleep(0.5)
    target_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zip_path, "r") as zf:
        members = zf.infolist()
        total = max(1, len(members))
        for idx, info in enumerate(members, 1):
            parts = Path(info.filename).parts
            rel = Path(*parts[1:]) if len(parts) > 1 and parts[0] == "VirtualQ-Office-Release" else Path(info.filename)
            if not str(rel) or str(rel) == ".":
                continue
            dest = target_dir / rel
            # Upgrade-safe: never overwrite existing user data or recordings
            if (rel.parts[0] in ("data", "recordings", "logs")) and dest.exists():
                continue
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, dest.open("wb") as dst:
                    dst.write(src.read())
            if progress_cb and idx % 25 == 0:
                progress_cb(int(idx * 90 / total), f"Extracting ({idx}/{total})...")

    if github_repo.strip():
        cfg_path = target_dir / "data" / "updater_config.json"
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(
            json.dumps({"github_repo": github_repo.strip(), "github_token": "", "auto_check_on_startup": True}, indent=2),
            encoding="utf-8",
        )

    exe_path = target_dir / "VirtualQ.exe"
    ico_path = target_dir / "virtualq.ico"
    if not ico_path.exists():
        ico_path = exe_path

    if make_desktop_shortcut:
        desktop = Path(os.environ.get("USERPROFILE", "~")).expanduser() / "Desktop"
        _create_shortcut(desktop / "VirtualQ.lnk", exe_path, ico_path)

    if make_start_shortcut:
        start_menu = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        if start_menu.exists():
            _create_shortcut(start_menu / "VirtualQ.lnk", exe_path, ico_path)

    (target_dir / "Uninstall_VirtualQ.bat").write_text(
        "@echo off\n"
        f'del /Q "%USERPROFILE%\\Desktop\\VirtualQ.lnk" 2>nul\n'
        f'del /Q "%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\VirtualQ.lnk" 2>nul\n'
        f'echo VirtualQ shortcuts removed. You can now delete "{target_dir}".\n'
        "pause\n",
        encoding="utf-8",
    )

    if run_firewall and (target_dir / "Configure_Windows_Firewall.bat").exists():
        subprocess.Popen(["cmd", "/c", str(target_dir / "Configure_Windows_Firewall.bat")])

    if progress_cb:
        progress_cb(100, "Installation Complete!")

    if launch_after and exe_path.exists():
        subprocess.Popen([str(exe_path)], cwd=str(target_dir))


def run_gui(default_dir: Path, default_repo: str) -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    root = tk.Tk()
    root.title(f"VirtualQ v{_APP_VERSION} — Office Installer")
    root.configure(bg="#0c0e13")
    root.resizable(True, True)

    tk.Label(root, text=f"VirtualQ v{_APP_VERSION}", font=("Segoe UI", 18, "bold"), fg="#f8fafc", bg="#0c0e13").pack(pady=(16, 2))
    tk.Label(root, text="Free Virtual Production Tracking, Lens Calibration & 3D/AI Suite", font=("Segoe UI", 9), fg="#94a3b8", bg="#0c0e13").pack(pady=(0, 12))

    # Pack bottom action bar FIRST so Install button is never clipped on HiDPI screens
    footer = tk.Frame(root, bg="#0c0e13")
    footer.pack(side="bottom", fill="x", padx=18, pady=(0, 16))

    frm = tk.Frame(root, bg="#141821", padx=16, pady=14)
    frm.pack(fill="both", expand=True, padx=18, pady=(0, 10))
    frm.columnconfigure(0, weight=1)

    tk.Label(frm, text="Install Folder:", fg="#cbd5e1", bg="#141821", font=("Segoe UI", 9, "bold")).grid(row=0, column=0, sticky="w")
    dir_var = tk.StringVar(value=str(default_dir))
    tk.Entry(frm, textvariable=dir_var, bg="#0c0e13", fg="#f8fafc", insertbackground="#fff", relief="flat").grid(row=1, column=0, sticky="we", pady=4, ipady=4)
    tk.Button(frm, text="Browse...", command=lambda: dir_var.set(filedialog.askdirectory() or dir_var.get()), bg="#1e293b", fg="#f8fafc", relief="flat", padx=10).grid(row=1, column=1, padx=(8, 0))

    tk.Label(frm, text="GitHub Auto-Update Repo (optional, owner/repo):", fg="#cbd5e1", bg="#141821", font=("Segoe UI", 9, "bold")).grid(row=2, column=0, sticky="w", pady=(8, 0))
    repo_var = tk.StringVar(value=default_repo)
    tk.Entry(frm, textvariable=repo_var, bg="#0c0e13", fg="#f8fafc", insertbackground="#fff", relief="flat").grid(row=3, column=0, columnspan=2, sticky="we", pady=4, ipady=4)

    desk_var = tk.BooleanVar(value=True)
    start_var = tk.BooleanVar(value=True)
    fw_var = tk.BooleanVar(value=True)
    launch_var = tk.BooleanVar(value=True)
    for idx, (txt, var) in enumerate([
        ("Create Desktop Shortcut", desk_var),
        ("Create Start Menu Shortcut", start_var),
        ("Configure Windows Firewall for iPhone Tracking", fw_var),
        ("Launch VirtualQ after installation", launch_var),
    ], 4):
        tk.Checkbutton(frm, text=txt, variable=var, bg="#141821", fg="#e2e8f0", selectcolor="#0c0e13", activebackground="#141821", activeforeground="#fff").grid(row=idx, column=0, columnspan=2, sticky="w")

    pbar = ttk.Progressbar(frm, mode="determinate", maximum=100)
    pbar.grid(row=8, column=0, columnspan=2, sticky="we", pady=(10, 4))
    status_var = tk.StringVar(value="Ready to install.")
    tk.Label(frm, textvariable=status_var, fg="#94a3b8", bg="#141821", font=("Segoe UI", 9)).grid(row=9, column=0, columnspan=2, sticky="w")

    def start_install(_event=None):
        btn.config(state="disabled")
        def worker():
            try:
                perform_install(
                    Path(dir_var.get()),
                    repo_var.get(),
                    desk_var.get(),
                    start_var.get(),
                    fw_var.get(),
                    launch_var.get(),
                    progress_cb=lambda pct, msg: root.after(0, lambda: (pbar.configure(value=pct), status_var.set(msg))),
                )
                root.after(0, lambda: (messagebox.showinfo("VirtualQ", "VirtualQ installed successfully!"), root.destroy()))
            except Exception as exc:
                root.after(0, lambda: (messagebox.showerror("Install Error", str(exc)), btn.config(state="normal")))
        threading.Thread(target=worker, daemon=True).start()

    btn = tk.Button(footer, text="Install VirtualQ", command=start_install, bg="#10b981", fg="#042f2e", font=("Segoe UI", 10, "bold"), relief="flat", padx=20, pady=8, cursor="hand2")
    btn.pack(side="right")
    tk.Button(footer, text="Cancel", command=root.destroy, bg="#1e293b", fg="#cbd5e1", font=("Segoe UI", 9), relief="flat", padx=14, pady=8).pack(side="right", padx=(0, 8))
    root.bind("<Return>", start_install)

    root.update_idletasks()
    w = max(580, root.winfo_reqwidth() + 28)
    h = max(480, root.winfo_reqheight() + 24)
    x = max(0, (root.winfo_screenwidth() - w) // 2)
    y = max(0, (root.winfo_screenheight() - h) // 2)
    root.geometry(f"{w}x{h}+{x}+{y}")
    root.minsize(w, h)
    root.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(description="VirtualQ Windows Installer")
    parser.add_argument("--silent", action="store_true")
    parser.add_argument("--dir", default=str(Path(os.environ.get("LOCALAPPDATA", "~")).expanduser() / "VirtualQ"))
    parser.add_argument("--repo", default="qtato/VirtualQ")
    parser.add_argument("--no-shortcuts", action="store_true")
    parser.add_argument("--no-firewall", action="store_true")
    parser.add_argument("--no-launch", action="store_true")
    args = parser.parse_args()

    if args.silent:
        perform_install(
            Path(args.dir),
            github_repo=args.repo,
            make_desktop_shortcut=not args.no_shortcuts,
            make_start_shortcut=not args.no_shortcuts,
            run_firewall=not args.no_firewall,
            launch_after=not args.no_launch,
            progress_cb=lambda pct, msg: print(f"[{pct}%] {msg}"),
        )
    else:
        run_gui(Path(args.dir), args.repo)


if __name__ == "__main__":
    main()
