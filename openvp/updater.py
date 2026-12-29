"""GitHub Releases Online Auto-Updater for VirtualQ."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel

from openvp import __version__
from openvp.paths import get_app_dir, get_data_dir, is_frozen


def parse_semver(version_str: str) -> tuple[int, int, int]:
    """Parse 'v1.2.3' or '1.2.3-beta' into (1, 2, 3)."""
    cleaned = version_str.strip().lstrip("vV")
    core = cleaned.split("-")[0].split("+")[0]
    parts = [int(p) for p in re.findall(r"\d+", core)[:3]]
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2])


class UpdaterConfig(BaseModel):
    github_repo: str = "qtato/VirtualQ"
    github_token: str = ""
    auto_check_on_startup: bool = True


class GitHubUpdater:
    """Checks GitHub Releases and performs atomic, data-safe self-updates."""

    def __init__(self, config_path: Optional[Path] = None):
        self.config_path = config_path or (get_data_dir() / "updater_config.json")
        self.config = self._load_config()
        self.status: dict[str, Any] = {
            "state": "idle",
            "progress_pct": 0,
            "message": "Ready",
            "last_check_result": None,
        }

    def _load_config(self) -> UpdaterConfig:
        if self.config_path.exists():
            try:
                return UpdaterConfig(**json.loads(self.config_path.read_text(encoding="utf-8")))
            except Exception:
                pass
        return UpdaterConfig()

    def save_config(
        self,
        github_repo: Optional[str] = None,
        github_token: Optional[str] = None,
        auto_check_on_startup: Optional[bool] = None,
    ) -> UpdaterConfig:
        if github_repo is not None:
            self.config.github_repo = github_repo.strip()
        if github_token is not None and github_token != "":
            self.config.github_token = github_token.strip()
        if auto_check_on_startup is not None:
            self.config.auto_check_on_startup = auto_check_on_startup
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(self.config.model_dump_json(indent=2), encoding="utf-8")
        return self.config

    def public_config(self) -> dict[str, Any]:
        return {
            "github_repo": self.config.github_repo,
            "auto_check_on_startup": self.config.auto_check_on_startup,
            "has_token": bool(self.config.github_token),
            "current_version": __version__,
        }

    def _pick_windows_asset(self, assets: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
        for a in assets:
            name = a.get("name", "")
            if name.lower().endswith(".zip") and "virtualq" in name.lower():
                return a
        for a in assets:
            name = a.get("name", "")
            if name.lower().endswith(".exe") and "virtualq-setup" in name.lower():
                return a
        for a in assets:
            name = a.get("name", "").lower()
            if name.endswith(".zip") or name.endswith(".exe"):
                return a
        return None

    def check_for_updates(self) -> dict[str, Any]:
        repo = self.config.github_repo.strip()
        if not repo or "/" not in repo:
            res = {
                "configured": False,
                "update_available": False,
                "current_version": __version__,
                "message": "Set your GitHub repository (owner/repo) in Updates settings to enable online updates.",
            }
            self.status["last_check_result"] = res
            return res

        self.status["state"] = "checking"
        self.status["message"] = f"Checking {repo}..."
        url = f"https://api.github.com/repos/{repo}/releases/latest"
        headers = {"User-Agent": f"VirtualQ-Updater/{__version__}", "Accept": "application/vnd.github+json"}
        if self.config.github_token:
            headers["Authorization"] = f"Bearer {self.config.github_token}"

        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            self.status["state"] = "error"
            self.status["message"] = f"Update check failed: {exc}"
            res = {
                "configured": True,
                "update_available": False,
                "current_version": __version__,
                "error": str(exc),
                "message": self.status["message"],
            }
            self.status["last_check_result"] = res
            return res

        latest_tag = data.get("tag_name", "0.0.0")
        update_available = parse_semver(latest_tag) > parse_semver(__version__)
        asset = self._pick_windows_asset(data.get("assets", []))

        res = {
            "configured": True,
            "update_available": update_available,
            "current_version": __version__,
            "latest_version": latest_tag.lstrip("vV"),
            "release_name": data.get("name", latest_tag),
            "release_notes": data.get("body", ""),
            "published_at": data.get("published_at", ""),
            "html_url": data.get("html_url", ""),
            "download_url": asset.get("browser_download_url", "") if asset else "",
            "asset_name": asset.get("name", "") if asset else "",
            "message": f"Update v{latest_tag.lstrip('vV')} available!" if update_available else "You are on the latest version.",
        }
        self.status["state"] = "idle"
        self.status["message"] = res["message"]
        self.status["last_check_result"] = res
        return res

    def start_download_and_apply(self, download_url: str, asset_name: str) -> dict[str, Any]:
        if not download_url:
            raise ValueError("Missing download_url")
        t = threading.Thread(
            target=self._download_worker,
            args=(download_url, asset_name or "VirtualQ-update.zip"),
            daemon=True,
        )
        t.start()
        return {"started": True, "asset_name": asset_name}

    def _download_worker(self, download_url: str, asset_name: str) -> None:
        app_dir = get_app_dir()
        staging = app_dir / "_update_staging"
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True, exist_ok=True)
        dest = staging / asset_name

        try:
            self.status["state"] = "downloading"
            self.status["progress_pct"] = 0
            self.status["message"] = f"Downloading {asset_name}..."
            headers = {"User-Agent": f"VirtualQ-Updater/{__version__}"}
            if self.config.github_token:
                headers["Authorization"] = f"Bearer {self.config.github_token}"

            req = urllib.request.Request(download_url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                downloaded = 0
                with dest.open("wb") as fh:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        fh.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            self.status["progress_pct"] = min(99, int(downloaded * 100 / total))

            self.status["progress_pct"] = 100
            if asset_name.lower().endswith(".zip"):
                self.status["state"] = "extracting"
                self.status["message"] = "Extracting update..."
                ext_dir = staging / "extracted"
                with zipfile.ZipFile(dest, "r") as zf:
                    zf.extractall(ext_dir)
                entries = [p for p in ext_dir.iterdir() if p.is_dir()]
                src_root = entries[0] if len(entries) == 1 and (entries[0] / "VirtualQ.exe").exists() else ext_dir

                bat_path = staging / "apply_update.bat"
                bat_path.write_text(
                    "@echo off\n"
                    "timeout /t 2 /nobreak >nul\n"
                    f'robocopy "{src_root}" "{app_dir}" /E /XD data recordings logs _update_staging /R:3 /W:1 >nul\n'
                    f'start "" "{app_dir}\\VirtualQ.exe"\n'
                    f'rmdir /S /Q "{staging}"\n',
                    encoding="utf-8",
                )
                self.status["state"] = "ready_to_restart"
                self.status["message"] = "Update ready! Restarting VirtualQ..."
                if is_frozen():
                    subprocess.Popen(["cmd", "/c", "start", "/min", "", str(bat_path)])
                    threading.Timer(1.0, lambda: os._exit(0)).start()
            elif asset_name.lower().endswith(".exe"):
                self.status["state"] = "ready_to_restart"
                self.status["message"] = "Launching silent installer..."
                if is_frozen():
                    subprocess.Popen([str(dest), "--silent", "--dir", str(app_dir), "--no-firewall"])
                    threading.Timer(1.0, lambda: os._exit(0)).start()
        except Exception as exc:
            self.status["state"] = "error"
            self.status["message"] = f"Update failed: {exc}"
