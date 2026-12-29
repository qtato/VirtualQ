"""Builds standalone VirtualQ-Office-Release/ and VirtualQ-v1.0-Windows-Portable.zip."""

from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw

from openvp import __version__
from openvp.lens.calibration import generate_apriltag_sheet_png, generate_charuco_board_png

REPO_DIR = Path(__file__).resolve().parent
WORKSPACE_DIR = REPO_DIR.parent
RELEASE_DIR = WORKSPACE_DIR / "VirtualQ-Office-Release"
ZIP_PATH = WORKSPACE_DIR / f"VirtualQ-v{__version__}-Windows-Portable.zip"
SETUP_EXE_NAME = f"VirtualQ-Setup-v{__version__}"
SETUP_EXE_PATH = WORKSPACE_DIR / f"{SETUP_EXE_NAME}.exe"


def create_icon(ico_path: Path) -> None:
    img = Image.new("RGBA", (256, 256), (15, 23, 42, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([16, 16, 240, 240], radius=44, fill=(20, 24, 33, 255), outline=(59, 130, 246, 255), width=8)
    draw.polygon([(70, 175), (128, 70), (186, 175)], outline=(16, 185, 129, 255), width=10)
    draw.ellipse([108, 125, 148, 165], fill=(59, 130, 246, 255))
    img.save(ico_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def build() -> None:
    ico_path = REPO_DIR / "openvp.ico"
    create_icon(ico_path)

    pyinstaller_exe = REPO_DIR / ".venv" / "Scripts" / "pyinstaller.exe"
    cmd = [
        str(pyinstaller_exe),
        "--onedir",
        "--noconfirm",
        "--clean",
        "--name", "VirtualQ",
        "--icon", str(ico_path),
        "--add-data", "openvp/static;openvp/static",
        "--hidden-import", "uvicorn.logging",
        "--hidden-import", "uvicorn.loops",
        "--hidden-import", "uvicorn.loops.auto",
        "--hidden-import", "uvicorn.protocols",
        "--hidden-import", "uvicorn.protocols.http",
        "--hidden-import", "uvicorn.protocols.http.auto",
        "--hidden-import", "uvicorn.protocols.http.h11_impl",
        "--hidden-import", "uvicorn.protocols.websockets",
        "--hidden-import", "uvicorn.protocols.websockets.auto",
        "--hidden-import", "uvicorn.protocols.websockets.websockets_impl",
        "--hidden-import", "uvicorn.lifespan",
        "--hidden-import", "uvicorn.lifespan.on",
        "--hidden-import", "segno",
        "--hidden-import", "exifread",
        "--hidden-import", "cv2",
        "--hidden-import", "serial",
        "--hidden-import", "multipart",
        "--hidden-import", "python_multipart",
        "--hidden-import", "cryptography",
        "--hidden-import", "cryptography.x509",
        "--hidden-import", "cryptography.hazmat.primitives.asymmetric.rsa",
        "--hidden-import", "cryptography.hazmat.backends.openssl",
        "openvp/desktop.py",
    ]
    subprocess.run(cmd, cwd=str(REPO_DIR), check=True)

    if RELEASE_DIR.exists():
        shutil.rmtree(RELEASE_DIR)
    dist_app = REPO_DIR / "dist" / "VirtualQ"
    shutil.copytree(dist_app, RELEASE_DIR)

    # Firewall helper
    (RELEASE_DIR / "Configure_Windows_Firewall.bat").write_text(
        "@echo off\n"
        "net session >nul 2>&1\n"
        "if %errorLevel% neq 0 (\n"
        "  powershell -Command \"Start-Process '%~f0' -Verb RunAs\"\n"
        "  exit /b\n"
        ")\n"
        "netsh advfirewall firewall add rule name=\"VirtualQ TCP 8865\" dir=in action=allow protocol=TCP localport=8865 profile=any >nul\n"
        "netsh advfirewall firewall add rule name=\"VirtualQ TCP 8866\" dir=in action=allow protocol=TCP localport=8866 profile=any >nul\n"
        "netsh advfirewall firewall add rule name=\"VirtualQ UDP 40001\" dir=in action=allow protocol=UDP localport=40001 profile=any >nul\n"
        "netsh advfirewall firewall add rule name=\"VirtualQ UDP 55550\" dir=in action=allow protocol=UDP localport=55550 profile=any >nul\n"
        "netsh advfirewall firewall add rule name=\"VirtualQ UDP 55552\" dir=in action=allow protocol=UDP localport=55552 profile=any >nul\n"
        "netsh advfirewall firewall add rule name=\"VirtualQ App\" dir=in action=allow program=\"%~dp0VirtualQ.exe\" profile=any >nul\n"
        "echo VirtualQ firewall rules added!\n"
        "pause\n",
        encoding="utf-8",
    )

    (RELEASE_DIR / "README.txt").write_text(
        f"VirtualQ v{__version__} - Portable Office Release (No Python Required)\n"
        "================================================================\n"
        "1. First time on a new PC: Right-click Configure_Windows_Firewall.bat -> Run as Administrator.\n"
        "2. Double-click VirtualQ.exe to launch the Control Room.\n"
        "3. Open Documentation\\START_HERE.html for the complete step-by-step team manual.\n"
        "4. Print Printable_Targets\\VirtualQ_ChArUco_A4_100pct.png at 100% scale for calibration.\n",
        encoding="utf-8",
    )

    # Documentation
    docs_dir = RELEASE_DIR / "Documentation"
    docs_dir.mkdir(exist_ok=True)
    shutil.copy2(REPO_DIR / "openvp" / "static" / "guide.html", docs_dir / "START_HERE.html")
    shutil.copy2(WORKSPACE_DIR / "VIRTUAL_PRODUCTION_GUIDE.md", docs_dir / "TECHNICAL_AND_EQUIPMENT_GUIDE.md")
    shutil.copy2(REPO_DIR / "integrations" / "unreal_ue58" / "UE58_SETUP.md", docs_dir / "UNREAL_ENGINE_58_SETUP.md")
    shutil.copy2(REPO_DIR / "integrations" / "ios_tracker_swift" / "IOS_BUILD_GUIDE.md", docs_dir / "IPHONE_SETUP_GUIDE.md")
    shutil.copy2(REPO_DIR / "integrations" / "esp32_fiz_encoder" / "BOM_AND_WIRING.md", docs_dir / "DIY_ESP32_FIZ_ENCODER.md")

    # Printable Targets
    targets_dir = RELEASE_DIR / "Printable_Targets"
    targets_dir.mkdir(exist_ok=True)
    (targets_dir / "VirtualQ_ChArUco_A4_100pct.png").write_bytes(generate_charuco_board_png())
    (targets_dir / "VirtualQ_AprilTags_36h11.png").write_bytes(generate_apriltag_sheet_png())

    # Integrations
    integ_dir = RELEASE_DIR / "Integrations"
    (integ_dir / "Blender_5x").mkdir(parents=True, exist_ok=True)
    (integ_dir / "Unreal_Engine_5.8").mkdir(parents=True, exist_ok=True)
    (integ_dir / "iPhone_Swift_App").mkdir(parents=True, exist_ok=True)
    (integ_dir / "DIY_ESP32_FIZ_Encoder").mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_DIR / "integrations" / "blender_addon" / "openvp_live_link.py", integ_dir / "Blender_5x" / "virtualq_live_link.py")
    ext_zip_release = integ_dir / "Blender_5x" / "virtualq_live_link_blender5x.zip"
    ext_zip_root = WORKSPACE_DIR / "virtualq_live_link_blender5x.zip"
    with zipfile.ZipFile(ext_zip_release, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(REPO_DIR / "integrations" / "blender_addon" / "blender_manifest.toml", arcname="blender_manifest.toml")
        zf.write(REPO_DIR / "integrations" / "blender_addon" / "openvp_live_link.py", arcname="__init__.py")
    shutil.copy2(ext_zip_release, ext_zip_root)
    shutil.copy2(REPO_DIR / "integrations" / "unreal_ue58" / "setup_openvp_ue58.py", integ_dir / "Unreal_Engine_5.8" / "setup_virtualq_ue58.py")
    shutil.copy2(REPO_DIR / "integrations" / "ios_tracker_swift" / "OpenVPTrackerApp.swift", integ_dir / "iPhone_Swift_App" / "VirtualQTrackerApp.swift")
    shutil.copy2(REPO_DIR / "integrations" / "esp32_fiz_encoder" / "openvp_fiz_encoder.ino", integ_dir / "DIY_ESP32_FIZ_Encoder" / "virtualq_fiz_encoder.ino")
    shutil.copytree(REPO_DIR / "VirtualQ-iOS", integ_dir / "VirtualQ-iOS", dirs_exist_ok=True)

    for sub in ("data", "recordings", "logs"):
        (RELEASE_DIR / sub).mkdir(exist_ok=True)
    shutil.copy2(ico_path, RELEASE_DIR / "virtualq.ico")
    shutil.copy2(REPO_DIR / "PUBLISHING_UPDATES.md", docs_dir / "PUBLISHING_UPDATES.md")

    # Create Portable ZIP
    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in RELEASE_DIR.rglob("*"):
            if file_path.is_file():
                zf.write(file_path, arcname=str(Path("VirtualQ-Office-Release") / file_path.relative_to(RELEASE_DIR)))

    # Build Single-File Windows GUI Installer (VirtualQ-Setup-v{ver}.exe)
    payload_dir = REPO_DIR / "build" / "payload"
    payload_dir.mkdir(parents=True, exist_ok=True)
    payload_zip = payload_dir / "VirtualQ-portable.zip"
    shutil.copy2(ZIP_PATH, payload_zip)

    setup_cmd = [
        str(pyinstaller_exe),
        "--onefile",
        "--windowed",
        "--noconfirm",
        "--clean",
        "--name", SETUP_EXE_NAME,
        "--icon", str(ico_path),
        "--add-data", f"{payload_zip};payload",
        "installer_gui.py",
    ]
    subprocess.run(setup_cmd, cwd=str(REPO_DIR), check=True)
    shutil.copy2(REPO_DIR / "dist" / f"{SETUP_EXE_NAME}.exe", SETUP_EXE_PATH)

    print(f"Built Release:   {RELEASE_DIR}")
    print(f"Built ZIP:       {ZIP_PATH} ({ZIP_PATH.stat().st_size / (1024*1024):.1f} MB)")
    print(f"Built Installer: {SETUP_EXE_PATH} ({SETUP_EXE_PATH.stat().st_size / (1024*1024):.1f} MB)")


if __name__ == "__main__":
    build()
