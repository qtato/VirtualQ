import SwiftUI

struct QuickGuideView: View {
    @Environment(\.dismiss) private var dismiss
    var pcURL: URL? = nil

    private let steps: [(String, String)] = [
        ("0. Gear on the Table", "Windows PC with VirtualQ, Mirrorless Camera + Lens, iPhone 17 Pro, Metal Cold-Shoe Mount, HDMI + USB 3.0 Capture Card, and printed ChArUco Board (100% scale)."),
        ("1. PC Setup", "Run VirtualQ-Setup-v1.4.0.exe. If Windows Firewall blocks connection, click 'Fix Windows Firewall' in '1. Setup & Phone'."),
        ("2. Mount Rig", "Clamp iPhone 17 Pro tightly on the mirrorless hot-shoe. Turn HDMI Info Display OFF on camera. Plug HDMI -> USB Capture Card -> PC USB 3.0. Best: USB-C Ethernet on iPhone (or 5GHz Wi-Fi)."),
        ("3. Setup & Pair iPhone", "In '1. Setup & Phone': tap Sensor Format & Focal Length (Auto-Match iPhone Camera stays ON). Scan HTTP 8865 QR -> tap '1. Trust Profile' (.mobileconfig) -> install & trust in Settings -> tap '2. Switch to HTTPS' (or scan directly with VirtualQ-iOS)."),
        ("4. Calibrate", "In '3. Calibrate': Scan Cameras -> 1. Open Camera -> 2. Auto-Capture: ON -> tilt ChArUco board for 10 frames -> 3. Solve Distortion. Upload 1 mirrorless + 1 iPhone ChArUco photo for 6-DoF Rig Offset."),
        ("5. UE 5.8 / Blender", "UE 5.8: OpenTrackIO UDP 55555 (or FreeD 40000). Blender 5.x: VirtualQ add-on UDP 55556."),
        ("6. Live Stage & Zero-Lag", "In '2. Live Stage': pick Tracking Feel (Zero-Lag / Balanced / Smooth), Start Live Footage, and slide HDMI Delay Sync (40-65ms) until background locks. Tap ZERO at start mark. Record Mirrorless -> ● REC -> SLATE -> Shoot -> ■ STOP."),
        ("7. Takes & Export", "In '4. Takes & Export': export Blender + AI Passes (.py Beauty/Depth/Normal), UE 5.8 Sequencer (.py), AI/3DGS transforms_ai.json, or .chan. Key 4K footage in CorridorKey.")
    ]

    var body: some View {
        NavigationStack {
            List {
                if let pcURL {
                    Section {
                        Link("📖 Open Full PC Guide in Safari", destination: pcURL)
                            .font(.headline)
                    }
                }
                ForEach(steps, id: \.0) { title, detail in
                    Section(title) {
                        Text(detail)
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                    }
                }
            }
            .navigationTitle("VirtualQ Step-by-Step")
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
    }
}
