# iPhone 17 Pro Setup (No Mac Required vs. Custom Swift App)

## Option A: Start Today on Windows (Zero Mac / Zero Cost)
1. Connect your iPhone 17 Pro to your router/PC using a **USB-C PD + Gigabit Ethernet Adapter** (disable Wi-Fi on iPhone for zero-jitter wired LAN).
2. Install **Unreal Live Link VCAM** (free) or **FreeD Tracker** / **VirtualProductionCamera** on the App Store:
   - Point FreeD output to `<PC-LAN-IP>:40001` — VirtualQ automatically ingests it, applies nodal offset + HDMI delay sync, and forwards OpenTrackIO + FreeD + Blender!
3. Open `http://<PC-LAN-IP>:8765/companion` in Safari on your iPhone 17 Pro for one-tap **Zero Stage Origin** and **Calibration Capture**.

## Option B: Custom OpenVP SwiftUI App (`OpenVPTrackerApp.swift`)
If you have access to a Mac with Xcode (free Apple ID):
1. Create a new iOS App in Xcode, add `NSCameraUsageDescription` to `Info.plist`.
2. Replace the app file with `OpenVPTrackerApp.swift` and deploy to your iPhone 17 Pro.
3. Streams unlimited 60Hz ARKit + LiDAR 6DoF poses to `<PC-LAN-IP>:55550`.
