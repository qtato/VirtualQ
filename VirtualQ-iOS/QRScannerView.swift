import SwiftUI
import AVFoundation

struct QRScannerView: View {
    @EnvironmentObject var appState: AppState
    @State private var manualIP: String = "192.168.1.100"
    @State private var showGuide = false

    var body: some View {
        ZStack {
            QRCameraPreview { scanned in
                if let url = URL(string: scanned), let host = url.host {
                    appState.connect(ip: host, port: url.port ?? 8865)
                }
            }
            .ignoresSafeArea()

            VStack {
                if !appState.pcIP.isEmpty {
                    Button("Reconnect to \(appState.pcIP)") {
                        appState.connect(ip: appState.pcIP, port: appState.httpPort)
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(.green)
                }
                HStack {
                    Spacer()
                    Button("📖 Guide") { showGuide = true }
                        .padding(.horizontal, 12).padding(.vertical, 6)
                        .background(.ultraThinMaterial, in: Capsule())
                        .font(.caption.bold())
                }
                .padding(.horizontal)
                .padding(.top, 12)
                Text("VirtualQ")
                    .font(.largeTitle.bold())
                Text("Point camera at the QR code on your PC")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                Spacer()
                RoundedRectangle(cornerRadius: 24)
                    .stroke(.green, lineWidth: 3)
                    .frame(width: 240, height: 240)
                Spacer()
                if !appState.pcIP.isEmpty {
                    Button("Reconnect to \(appState.pcIP)") {
                        appState.connect(ip: appState.pcIP, port: appState.httpPort)
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(.green)
                }
                HStack {
                    TextField("Or enter PC IP", text: $manualIP)
                        .textFieldStyle(.roundedBorder)
                    Button("Connect") {
                        appState.connect(ip: manualIP, port: 8865)
                    }
                    .buttonStyle(.borderedProminent)
                }
                .padding()
                .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 18))
                .padding()
            }
        }
        .sheet(isPresented: $showGuide) {
            QuickGuideView()
        }
    }
}

struct QRCameraPreview: UIViewControllerRepresentable {
    let onCode: (String) -> Void

    func makeUIViewController(context: Context) -> ScannerVC {
        let vc = ScannerVC()
        vc.onCode = onCode
        return vc
    }
    func updateUIViewController(_ uiViewController: ScannerVC, context: Context) {}

    final class ScannerVC: UIViewController, AVCaptureMetadataOutputObjectsDelegate {
        var onCode: ((String) -> Void)?
        private let session = AVCaptureSession()
        private var previewLayer: AVCaptureVideoPreviewLayer?

        override func viewDidLoad() {
            super.viewDidLoad()
            guard let dev = AVCaptureDevice.default(for: .video),
                  let input = try? AVCaptureDeviceInput(device: dev),
                  session.canAddInput(input) else { return }
            session.addInput(input)
            let out = AVCaptureMetadataOutput()
            if session.canAddOutput(out) {
                session.addOutput(out)
                out.setMetadataObjectsDelegate(self, queue: .main)
                out.metadataObjectTypes = [.qr]
            }
            let layer = AVCaptureVideoPreviewLayer(session: session)
            layer.frame = view.bounds
            layer.videoGravity = .resizeAspectFill
            view.layer.addSublayer(layer)
            self.previewLayer = layer
            DispatchQueue.global(qos: .userInitiated).async { self.session.startRunning() }
        }

        override func viewDidLayoutSubviews() {
            super.viewDidLayoutSubviews()
            previewLayer?.frame = view.bounds
        }

        func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput metadataObjects: [AVMetadataObject], from connection: AVCaptureConnection) {
            if let obj = metadataObjects.first as? AVMetadataMachineReadableCodeObject, let val = obj.stringValue {
                session.stopRunning()
                onCode?(val)
            }
        }
    }
}
