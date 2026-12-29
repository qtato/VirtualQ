# Unreal Engine 5.8 + VirtualQ Setup Guide

Your PC has **Unreal Engine 5.8** installed with native `LiveLinkOpenTrackIO`, `LiveLinkFreeD`, `CameraCalibration`, `LensComponent`, and `CompositePlane` plugins.

1. **Enable Plugins** (`Edit > Plugins`):
   - `LiveLinkOpenTrackIO`
   - `LiveLinkFreeD`
   - `CameraCalibration` & `LensComponent`
   - `Composure` (for live green-screen preview)
2. **Add Live Link Source** (`Window > Virtual Production > Live Link`):
   - Click `+ Source` -> **OpenTrackIO Source** -> Set UDP Port `55555` (recommended — carries 6DoF + Focal Length + Focus + F-Stop + Brown-Conrady Lens Distortion).
   - Or `+ Source` -> **FreeD Source** -> Set UDP Port `40000`.
3. **Spawn & Link Camera**:
   - Run `setup_virtualq_ue58.py` via `Tools > Execute Python Script` (or place a `CineCameraActor`).
   - Add **LiveLinkComponentController** and **LensComponent** to the `CineCameraActor`.
   - Select your OpenVP subject in `LiveLinkComponentController` and enable `Apply Distortion` on `LensComponent`.
4. **Green Screen Sync**:
   - In VirtualQ (`http://localhost:8765`), adjust **HDMI Video Delay Sync (ms)** (typically `33–80 ms` for USB HDMI capture cards) until fast camera pans have zero background slip.
   - For final 4K/ProRes hair-detail keying, record clean camera video + Take Recorder, then key with **CorridorKey** (`C:\Program Files\CorridorKey`).
