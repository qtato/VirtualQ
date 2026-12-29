import SwiftUI

@main
struct VirtualQApp: App {
    @StateObject private var appState = AppState()

    var body: some Scene {
        WindowGroup {
            if appState.isPaired {
                DirectorHUDView()
                    .environmentObject(appState)
                    .preferredColorScheme(.dark)
            } else {
                QRScannerView()
                    .environmentObject(appState)
                    .preferredColorScheme(.dark)
            }
        }
    }
}

struct LensOption: Identifiable, Hashable {
    let id: String
    let label: String
}

final class AppState: ObservableObject {
    @AppStorage("vq_pc_ip") var pcIP: String = ""
    @AppStorage("vq_http_port") var httpPort: Int = 8865
    @Published var isPaired: Bool = false
    @Published var isOnline: Bool = false
    @Published var isRecording: Bool = false
    @Published var recordedFrames: Int = 0
    @Published var activeSource: String = "simulator"
    @Published var focalMM: Double = 35.0
    @Published var hfovDeg: Double = 54.4
    @Published var phoneZoomFactor: Double = 1.0
    @Published var trackingFeel: String = "balanced"
    @Published var cropBox: CGRect = CGRect(x: 0.15, y: 0.15, width: 0.70, height: 0.70)
    @Published var calFrames: Int = 0
    @Published var calAutoCapture: Bool = false
    @Published var videoDelayMs: Double = 0.0
    @Published var lenses: [LensOption] = []
    @Published var selectedLensId: String = ""
    @Published var statusMessage: String = ""
    @Published var availableUpdateVersion: String? = nil
    @Published var updateNotes: String = ""
    @Published var updateIpaURL: String = ""
    @Published var showUpdateApproval: Bool = false
    let altStoreSourceURL = "https://raw.githubusercontent.com/qtato/VirtualQ/main/altstore-source.json"

    var currentAppVersion: String {
        (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "1.5.0"
    }

    private var pollTimer: Timer?

    func connect(ip: String, port: Int) {
        pcIP = ip
        httpPort = (port == 8866 || port == 8766) ? (port - 1) : port
        isPaired = true
        fetchLenses()
        startPolling()
        checkForAppUpdate(manual: false)
    }

    func checkForAppUpdate(manual: Bool = false) {
        guard let url = URL(string: "https://api.github.com/repos/qtato/VirtualQ/releases/latest") else { return }
        var req = URLRequest(url: url)
        req.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        URLSession.shared.dataTask(with: req) { [weak self] data, _, _ in
            guard let self, let data,
                  let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let tag = json["tag_name"] as? String else { return }
            let remote = tag.trimmingCharacters(in: CharacterSet(charactersIn: "vV"))
            guard self.isVersion(remote, newerThan: self.currentAppVersion) else {
                if manual {
                    DispatchQueue.main.async { self.statusMessage = "Up to date (v\(self.currentAppVersion))" }
                }
                return
            }
            let assets = (json["assets"] as? [[String: Any]]) ?? []
            let ipaAsset = assets.first(where: { (($0["name"] as? String) ?? "").lowercased().hasSuffix(".ipa") })
            let ipaURL = (ipaAsset?["browser_download_url"] as? String) ?? "https://github.com/qtato/VirtualQ/releases/latest"
            let notes = (json["body"] as? String) ?? "New VirtualQ iOS update available."
            DispatchQueue.main.async {
                self.availableUpdateVersion = remote
                self.updateNotes = notes
                self.updateIpaURL = ipaURL
                let seenKey = "vq_seen_update_\(remote)"
                if manual || !UserDefaults.standard.bool(forKey: seenKey) {
                    UserDefaults.standard.set(true, forKey: seenKey)
                    self.showUpdateApproval = true
                }
            }
        }.resume()
    }

    private func isVersion(_ a: String, newerThan b: String) -> Bool {
        let pa = a.split(separator: ".").map { Int($0) ?? 0 }
        let pb = b.split(separator: ".").map { Int($0) ?? 0 }
        let count = max(pa.count, pb.count)
        for i in 0..<count {
            let va = i < pa.count ? pa[i] : 0
            let vb = i < pb.count ? pb[i] : 0
            if va != vb { return va > vb }
        }
        return false
    }

    func disconnect() {
        pollTimer?.invalidate()
        pollTimer = nil
        isPaired = false
        isOnline = false
    }

    func startPolling() {
        pollTimer?.invalidate()
        pollTimer = Timer.scheduledTimer(withTimeInterval: 0.3, repeats: true) { [weak self] _ in
            self?.fetchState()
        }
        fetchState()
    }

    func fetchState() {
        guard let url = URL(string: "http://\(pcIP):\(httpPort)/api/state") else { return }
        URLSession.shared.dataTask(with: url) { [weak self] data, _, err in
            guard let self, let data, err == nil,
                  let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                DispatchQueue.main.async { self?.isOnline = false }
                return
            }
            DispatchQueue.main.async {
                self.isOnline = true
                self.isRecording = (json["recording"] as? Bool) ?? false
                self.recordedFrames = (json["recorded_frames"] as? Int) ?? 0
                self.activeSource = (json["active_source"] as? String) ?? "simulator"
                self.calFrames = (json["calibrator_frames"] as? Int) ?? 0
                self.calAutoCapture = (json["calibrator_auto_capture"] as? Bool) ?? false
                if let lens = json["lens"] as? [String: Any] {
                    self.focalMM = (lens["current_focal_mm"] as? Double) ?? self.focalMM
                    if let lid = lens["id"] as? String { self.selectedLensId = lid }
                }
                if let vm = json["viewport_match"] as? [String: Any] {
                    self.hfovDeg = (vm["mirrorless_hfov_deg"] as? Double) ?? self.hfovDeg
                    self.phoneZoomFactor = (vm["phone_zoom_factor"] as? Double) ?? self.phoneZoomFactor
                    if let cb = vm["crop_box_norm"] as? [String: Double],
                       let x = cb["x"], let y = cb["y"], let w = cb["w"], let h = cb["h"] {
                        self.cropBox = CGRect(x: x, y: y, width: w, height: h)
                    }
                }
            }
        }.resume()
    }

    func fetchLenses() {
        guard let url = URL(string: "http://\(pcIP):\(httpPort)/api/lenses") else { return }
        URLSession.shared.dataTask(with: url) { [weak self] data, _, _ in
            guard let self, let data,
                  let arr = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]] else { return }
            let opts = arr.compactMap { item -> LensOption? in
                guard let id = item["id"] as? String else { return nil }
                let make = (item["make"] as? String) ?? ""
                let model = (item["model"] as? String) ?? id
                return LensOption(id: id, label: "\(make) \(model)".trimmingCharacters(in: .whitespaces))
            }
            DispatchQueue.main.async { self.lenses = opts }
        }.resume()
    }

    func selectLens(id: String) {
        selectedLensId = id
        postAction("/api/lenses/select", body: ["id": id])
    }

    func setAutoCapture(_ enabled: Bool) {
        calAutoCapture = enabled
        postAction("/api/calibration/auto-capture", body: ["enabled": enabled])
    }

    func setVideoDelay(_ ms: Double) {
        videoDelayMs = ms
        postAction("/api/sync-config", body: [
            "one_euro_enabled": trackingFeel != "zero",
            "min_cutoff": trackingFeel == "smooth" ? 2.5 : (trackingFeel == "zero" ? 12.0 : 8.0),
            "beta": trackingFeel == "smooth" ? 0.15 : (trackingFeel == "zero" ? 0.8 : 0.45),
            "d_cutoff": 1.0,
            "video_delay_ms": ms, "prediction_ms": 0.0
        ])
    }

    func setTrackingFeel(_ mode: String) {
        trackingFeel = mode
        setVideoDelay(videoDelayMs)
    }

    func captureCalFrame() { postAction("/api/calibration/capture") }
    func solveCal() { postAction("/api/calibration/solve") }

    func postAction(_ path: String, body: [String: Any]? = nil) {
        guard let url = URL(string: "http://\(pcIP):\(httpPort)\(path)") else { return }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        if let body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        }
        URLSession.shared.dataTask(with: req).resume()
    }
}
