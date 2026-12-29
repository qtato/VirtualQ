import SwiftUI
import ARKit
import SceneKit

struct DirectorHUDView: View {
    @EnvironmentObject var appState: AppState
    @StateObject private var tracker = ARTrackingEngine()
    @State private var showSlate = false
    @State private var showControls = false
    @State private var showGuide = false
    @State private var autoMatchFill = true

    var body: some View {
        ZStack {
            ARCameraView(session: tracker.session)
                .scaleEffect(autoMatchFill ? max(1.0, min(3.0, appState.phoneZoomFactor)) : 1.0)
                .clipped()
                .ignoresSafeArea()

            // Calibrated Mirrorless Frame-Lines
            GeometryReader { geo in
                let b = appState.cropBox
                Rectangle()
                    .stroke(Color.green, lineWidth: 2)
                    .frame(width: geo.size.width * b.width, height: geo.size.height * b.height)
                    .position(x: geo.size.width * (b.minX + b.width / 2), y: geo.size.height * (b.minY + b.height / 2))
            }
            .allowsHitTesting(false)

            HStack {
                VStack(alignment: .leading, spacing: 8) {
                    HStack(spacing: 6) {
                        Text(appState.isOnline ? "🟢 \(appState.pcIP)" : "🔴 \(appState.pcIP)")
                            .padding(.horizontal, 10).padding(.vertical, 6)
                            .background(.ultraThinMaterial, in: Capsule())
                        Text(tracker.trackingQuality)
                            .padding(.horizontal, 10).padding(.vertical, 6)
                            .background(.ultraThinMaterial, in: Capsule())
                        Text("\(Int(appState.focalMM))mm | \(Int(appState.hfovDeg))°")
                            .padding(.horizontal, 10).padding(.vertical, 6)
                            .background(.ultraThinMaterial, in: Capsule())
                        Text("\(tracker.measuredHz)Hz \(tracker.livePoseText)")
                            .padding(.horizontal, 10).padding(.vertical, 6)
                            .background(.ultraThinMaterial, in: Capsule())
                        Text(tracker.liveXYZText)
                            .padding(.horizontal, 10).padding(.vertical, 6)
                            .background(.ultraThinMaterial, in: Capsule())
                        if let upd = appState.availableUpdateVersion {
                            Button("⬆️ v\(upd)") { appState.showUpdateApproval = true }
                                .padding(.horizontal, 10).padding(.vertical, 6)
                                .background(Color.blue.opacity(0.85), in: Capsule())
                                .foregroundStyle(.white)
                        }
                    }
                    .font(.caption.bold())

                    Button("⚙️ Controls") { showControls = true }
                        .padding(.horizontal, 12).padding(.vertical, 7)
                        .background(.ultraThinMaterial, in: Capsule())
                        .font(.caption.bold())

                    Spacer()
                }
                Spacer()
                VStack(spacing: 12) {
                    Button(appState.isRecording ? "■ \(appState.recordedFrames)" : "● REC") {
                        appState.isRecording.toggle()
                        appState.postAction(appState.isRecording ? "/api/takes/start" : "/api/takes/stop",
                                            body: appState.isRecording ? ["name": "iPhoneTake", "fps": 30] : nil)
                    }
                    .frame(width: 64, height: 64)
                    .background(Color.red.opacity(0.85), in: Circle())
                    .foregroundStyle(.white).bold()

                    Button(tracker.isStreaming ? "TRACK\nON" : "TRACK\nOFF") {
                        if tracker.isStreaming { tracker.stop() } else { tracker.start(host: appState.pcIP) }
                    }
                    .frame(width: 64, height: 54)
                    .background(tracker.isStreaming ? Color.green.opacity(0.8) : Color.black.opacity(0.55), in: RoundedRectangle(cornerRadius: 14))
                    .foregroundStyle(.white).font(.caption.bold())

                    Button("ZERO") { appState.postAction("/api/zero") }
                        .frame(width: 64, height: 48)
                        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 14))

                    Button("SLATE") {
                        showSlate = true
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.18) { showSlate = false }
                    }
                    .frame(width: 64, height: 48)
                    .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 14))
                }
            }
            .padding()

            if showSlate {
                Color.white.ignoresSafeArea()
                    .overlay(Text("CLAP!").font(.largeTitle.bold()).foregroundStyle(.black))
            }
        }
        .onAppear {
            UIApplication.shared.isIdleTimerDisabled = true
            tracker.start(host: appState.pcIP)
        }
        .onDisappear {
            UIApplication.shared.isIdleTimerDisabled = false
            tracker.stop()
        }
        .sheet(isPresented: $showControls) {
            NavigationStack {
                Form {
                    Section("Mirrorless Lens") {
                        Toggle("Auto-Match Fill", isOn: $autoMatchFill)
                        Toggle("iPhone Auto-Focus", isOn: Binding(
                            get: { tracker.autoFocusEnabled },
                            set: { tracker.setAutoFocus($0) }
                        ))
                        if !appState.lenses.isEmpty {
                            Picker("Active Lens", selection: Binding(
                                get: { appState.selectedLensId },
                                set: { appState.selectLens(id: $0) }
                            )) {
                                ForEach(appState.lenses) { l in
                                    Text(l.label).tag(l.id)
                                }
                            }
                        } else {
                            Text("Loading lenses from PC...")
                        }
                    }
                    Section("ChArUco Calibration (\(appState.calFrames)/10)") {
                        Toggle("Auto-Capture (Move Board)", isOn: Binding(
                            get: { appState.calAutoCapture },
                            set: { appState.setAutoCapture($0) }
                        ))
                        Button("Capture Frame (PC Camera)") { appState.captureCalFrame() }
                        Button("Solve Lens Distortion") { appState.solveCal() }
                    }
                    Section("Tracking Feel") {
                        Picker("Feel", selection: Binding(
                            get: { appState.trackingFeel },
                            set: { appState.setTrackingFeel($0) }
                        )) {
                            Text("⚡ Zero-Lag").tag("zero")
                            Text("🎯 Balanced").tag("balanced")
                            Text("🎥 Smooth").tag("smooth")
                        }
                        .pickerStyle(.segmented)
                    }
                    Section("HDMI Video Delay Sync: \(Int(appState.videoDelayMs)) ms") {
                        Slider(value: Binding(
                            get: { appState.videoDelayMs },
                            set: { appState.setVideoDelay($0) }
                        ), in: 0...200, step: 5)
                    }
                    Section("Connection") {
                        Text("App Version: v\(appState.currentAppVersion)")
                            .foregroundStyle(.secondary)
                        Button("Check for iPhone App Update") { appState.checkForAppUpdate(manual: true) }
                        if !appState.statusMessage.isEmpty {
                            Text(appState.statusMessage).font(.caption).foregroundStyle(.secondary)
                        }
                        Button("📖 Step-by-Step Guide") { showGuide = true }
                        Button("Reset ARKit World") { tracker.resetTracking() }
                        Button("Disconnect / Re-Scan QR", role: .destructive) {
                            showControls = false
                            tracker.stop()
                            appState.disconnect()
                        }
                    }
                }
                .navigationTitle("VirtualQ Controls")
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Done") { showControls = false }
                    }
                }
            }
            .presentationDetents([.medium, .large])
            .sheet(isPresented: $showGuide) {
                QuickGuideView(pcURL: URL(string: "http://\(appState.pcIP):\(appState.httpPort)/docs-guide"))
            }
        }
        .sheet(isPresented: $appState.showUpdateApproval) {
            NavigationStack {
                VStack(alignment: .leading, spacing: 14) {
                    Text("VirtualQ v\(appState.availableUpdateVersion ?? "") Available")
                        .font(.title3.bold())
                    Text("Current: v\(appState.currentAppVersion)  →  New: v\(appState.availableUpdateVersion ?? "")")
                        .font(.subheadline).foregroundStyle(.secondary)
                    ScrollView {
                        Text(appState.updateNotes)
                            .font(.callout)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .frame(maxHeight: 160)
                    if let srcEnc = appState.altStoreSourceURL.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed),
                       let sideURL = URL(string: "sidestore://source?url=\(srcEnc)") {
                        Link("Approve & Update via SideStore (Wi-Fi)", destination: sideURL)
                            .buttonStyle(.borderedProminent)
                            .frame(maxWidth: .infinity)
                    }
                    if let srcEnc = appState.altStoreSourceURL.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed),
                       let altURL = URL(string: "altstore://source?url=\(srcEnc)") {
                        Link("Approve & Update via AltStore", destination: altURL)
                            .buttonStyle(.bordered)
                            .frame(maxWidth: .infinity)
                    }
                    if let ipaURL = URL(string: appState.updateIpaURL) {
                        Link("Download .ipa Directly", destination: ipaURL)
                            .buttonStyle(.bordered)
                            .frame(maxWidth: .infinity)
                    }
                    Spacer()
                }
                .padding()
                .navigationTitle("Approve App Update")
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Not Now") { appState.showUpdateApproval = false }
                    }
                }
            }
            .presentationDetents([.medium])
        }
    }
}

struct ARCameraView: UIViewRepresentable {
    let session: ARSession
    func makeUIView(context: Context) -> ARSCNView {
        let v = ARSCNView()
        v.session = session
        return v
    }
    func updateUIView(_ uiView: ARSCNView, context: Context) {}
}
