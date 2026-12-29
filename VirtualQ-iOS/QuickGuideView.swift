import SwiftUI

struct QuickGuideView: View {
    @Environment(\.dismiss) private var dismiss
    var pcURL: URL? = nil

    private let steps: [(String, String)] = [
        ("0. Gear Checklist", "Windows PC with VirtualQ, Mirrorless Camera + Lens + SD card, iPhone 17 Pro, Metal Cold-Shoe Mount, HDMI + USB 3.0 Capture Card, USB-C Ethernet (or 5GHz Wi-Fi), and printed ChArUco Board (100% scale)."),
        ("1. PC Setup & Updates", "Run VirtualQ-Setup-v1.4.3.exe. If Firewall blocks connection, click 'Fix Windows Firewall' in '1. Setup & Phone'. Click 'Updates' in top bar anytime for 1-click GitHub updates (qtato/VirtualQ)."),
        ("2. Mount Rig", "Clamp iPhone 17 Pro tightly on mirrorless hot-shoe (never bump after tightening). Set HDMI Info Display = OFF on camera. Plug HDMI -> USB 3.0 Capture Card -> PC blue USB 3.0 port."),
        ("3. Pair iPhone (6-DoF)", "In '1. Setup & Phone': tap Sensor Format & Focal Length (Auto-Match ON). Native App: scan QR and wait for 'LiDAR OK' + '60Hz' (UDP 55550). Safari: scan HTTP 8865 QR -> install '1. Trust Profile' -> '2. Switch to HTTPS' -> tap '6-DoF VISION' with printed AprilTags."),
        ("4. Calibrate (Once Per Lens)", "In '3. Calibrate': Scan Cameras -> 1. Open Camera -> 2. Auto-Capture: ON -> tilt ChArUco board for 10 frames -> 3. Solve Distortion (RMS < 1.0px). Upload 1 mirrorless + 1 iPhone ChArUco photo for 6-DoF Rig Offset."),
        ("5. UE 5.8 / Blender", "UE 5.8: Live Link -> + Source -> OpenTrackIO UDP 55555 (or FreeD 40000). Blender 5.x: drag & drop virtualq_live_link_blender5x.zip onto Blender -> Start VirtualQ Listener (UDP 55556)."),
        ("6. Shoot & 3-Button Clap", "In '2. Live Stage': pick 'Zero-Lag', Start Live Footage, slide HDMI Delay Sync (40-65ms) until background locks. Tap ZERO at start mark. Order: Record Mirrorless -> ● REC -> SLATE/Clap -> Shoot -> ■ STOP."),
        ("7. Post & AI Export", "In '4. Takes & Export': export Blender + AI Passes (.py Beauty/Depth/Normal), UE 5.8 Sequencer (.py), AI/3DGS transforms_ai.json, or .chan. Key 4K footage in CorridorKey.")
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
