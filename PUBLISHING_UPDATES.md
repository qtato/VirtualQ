# Publishing Online Updates for VirtualQ (GitHub Releases)

Just like QinpoRoto, VirtualQ checks **GitHub Releases** so you never need to resend installers to your coworkers.

## 1. One-Time Setup
1. Create a GitHub repository (e.g. `yourname/VirtualQ`).
2. In VirtualQ, click **`🔄 Updates`** → enter `yourname/VirtualQ` → click **`Save Repo`**.
   *(Or pass `--repo yourname/VirtualQ` when running `build_release.py` so it is pre-configured for all coworkers!)*

## 2. How to Push a New Update to All Office PCs
1. Bump `__version__` in `openvp/__init__.py` (e.g. `"1.0.1"`).
2. Run:
   ```powershell
   .\.venv\Scripts\python.exe build_release.py
   ```
3. On GitHub → **Releases** → **Draft a new release**:
   - Tag: **`v1.0.1`**
   - Attach **`VirtualQ-v1.0.1-Windows-Portable.zip`** (and optionally `VirtualQ-Setup-v1.0.1.exe`).
   - Click **Publish release**.

Your coworkers simply click **`⬆ Update v1.0.1!`** inside VirtualQ — it downloads, swaps `VirtualQ.exe` + `_internal/`, preserves all their lens calibrations and recorded takes, and restarts automatically!
