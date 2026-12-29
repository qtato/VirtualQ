import Foundation
import ARKit
import Network
import simd
import UIKit

final class ARTrackingEngine: NSObject, ObservableObject, ARSessionDelegate {
    let session = ARSession()
    private var connOTIO: NWConnection?
    private var connFreeD: NWConnection?
    @Published var isStreaming = false
    @Published var sendFreeD = false
    @Published var autoFocusEnabled = true
    @Published var trackingQuality = "Ready"
    @Published var livePoseText = "0° / 0°"
    @Published var liveXYZText = "X 0.00  Y 0.00  Z 0.00"
    @Published var measuredHz: Int = 0

    private var frameCount = 0
    private var lastHzTime = Date()
    private var orientZRad: Float = 0
    private var orientObserver: NSObjectProtocol?

    private func updateInterfaceOrientation() {
        DispatchQueue.main.async {
            let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            let io = scenes.first?.interfaceOrientation ?? .landscapeRight
            switch io {
            case .portrait:
                self.orientZRad = Float.pi / 2.0
            case .landscapeLeft:
                self.orientZRad = Float.pi
            case .portraitUpsideDown:
                self.orientZRad = -Float.pi / 2.0
            default:
                self.orientZRad = 0.0
            }
        }
    }
    private var currentConfig: ARWorldTrackingConfiguration {
        let cfg = ARWorldTrackingConfiguration()
        cfg.worldAlignment = .gravity
        cfg.planeDetection = [.horizontal, .vertical]
        cfg.isAutoFocusEnabled = autoFocusEnabled
        if let best60 = ARWorldTrackingConfiguration.supportedVideoFormats.first(where: { $0.framesPerSecond == 60 }) {
            cfg.videoFormat = best60
        }
        if ARWorldTrackingConfiguration.supportsSceneReconstruction(.mesh) {
            cfg.sceneReconstruction = .mesh
        }
        if ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth) {
            cfg.frameSemantics.insert(.sceneDepth)
        }
        return cfg
    }

    func start(host: String, port: UInt16 = 55550, freedPort: UInt16 = 40001) {
        connOTIO = NWConnection(host: NWEndpoint.Host(host), port: NWEndpoint.Port(rawValue: port)!, using: .udp)
        connOTIO?.start(queue: .global(qos: .userInteractive))

        if sendFreeD {
            connFreeD = NWConnection(host: NWEndpoint.Host(host), port: NWEndpoint.Port(rawValue: freedPort)!, using: .udp)
            connFreeD?.start(queue: .global(qos: .userInteractive))
        }

        session.delegate = self
        session.run(currentConfig)
        isStreaming = true
        updateInterfaceOrientation()
        UIDevice.current.beginGeneratingDeviceOrientationNotifications()
        orientObserver = NotificationCenter.default.addObserver(
            forName: UIDevice.orientationDidChangeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            self?.updateInterfaceOrientation()
        }
    }

    func resetTracking() {
        session.run(currentConfig, options: [.resetTracking, .removeExistingAnchors])
    }

    func setAutoFocus(_ enabled: Bool) {
        autoFocusEnabled = enabled
        if isStreaming {
            session.run(currentConfig)
        }
    }

    func stop() {
        session.pause()
        connOTIO?.cancel()
        connFreeD?.cancel()
        if let obs = orientObserver {
            NotificationCenter.default.removeObserver(obs)
            orientObserver = nil
        }
        isStreaming = false
    }

    func session(_ session: ARSession, cameraDidChangeTrackingState camera: ARCamera) {
        DispatchQueue.main.async {
            switch camera.trackingState {
            case .normal:
                self.trackingQuality = "LiDAR OK"
            case .notAvailable:
                self.trackingQuality = "Unavailable"
            case .limited(let reason):
                switch reason {
                case .initializing: self.trackingQuality = "Initializing"
                case .relocalizing: self.trackingQuality = "Relocalizing"
                case .excessiveMotion: self.trackingQuality = "Fast Motion"
                case .insufficientFeatures: self.trackingQuality = "Low Light"
                @unknown default: self.trackingQuality = "Limited"
                }
            }
        }
    }

    func session(_ session: ARSession, didUpdate frame: ARFrame) {
        guard isStreaming else { return }
        let t = frame.camera.transform

        // ARKit (+X right, +Y up, -Z forward) -> OpenTrackIO (+X right, +Y forward, +Z up)
        let x = Double(t.columns.3.x)
        let y = Double(-t.columns.3.z)
        let z = Double(t.columns.3.y)

        let c = simd_float3x3(columns: (
            SIMD3<Float>(1, 0, 0),
            SIMD3<Float>(0, 0, 1),
            SIMD3<Float>(0, -1, 0)
        ))
        let rAR = simd_float3x3(columns: (
            SIMD3<Float>(t.columns.0.x, t.columns.0.y, t.columns.0.z),
            SIMD3<Float>(t.columns.1.x, t.columns.1.y, t.columns.1.z),
            SIMD3<Float>(t.columns.2.x, t.columns.2.y, t.columns.2.z)
        ))
        let oz = orientZRad
        let cz = cos(oz), sz = sin(oz)
        let rOrient = simd_float3x3(columns: (
            SIMD3<Float>(cz, sz, 0),
            SIMD3<Float>(-sz, cz, 0),
            SIMD3<Float>(0, 0, 1)
        ))
        let rARAligned = rAR * rOrient
        let rOT = c * rARAligned * c.transpose

        let sx = max(-1.0, min(1.0, Double(rOT.columns.1.z)))
        let tilt = asin(sx) * 180.0 / .pi
        let pan = atan2(-Double(rOT.columns.1.x), Double(rOT.columns.1.y)) * 180.0 / .pi
        let roll = atan2(-Double(rOT.columns.0.z), Double(rOT.columns.2.z)) * 180.0 / .pi

        let payload = "{\"translation\":{\"x\":\(x),\"y\":\(y),\"z\":\(z)},\"rotation\":{\"pan\":\(pan),\"tilt\":\(tilt),\"roll\":\(roll)}}"
        if let data = payload.data(using: .utf8) {
            connOTIO?.send(content: data, completion: .idempotent)
        }

        if sendFreeD {
            let freed = encodeFreeD(x: x, y: y, z: z, pan: pan, tilt: tilt, roll: roll)
            connFreeD?.send(content: freed, completion: .idempotent)
        }

        frameCount += 1
        let now = Date()
        let dt = now.timeIntervalSince(lastHzTime)
        if dt >= 0.5 {
            let hz = Int(round(Double(frameCount) / dt))
            frameCount = 0
            lastHzTime = now
            DispatchQueue.main.async {
                self.measuredHz = hz
                self.livePoseText = String(format: "%.0f° / %.0f°", pan, tilt)
                self.liveXYZText = String(format: "X %.2f  Y %.2f  Z %.2f", x, y, z)
            }
        }
    }

    private func encodeFreeD(x: Double, y: Double, z: Double, pan: Double, tilt: Double, roll: Double) -> Data {
        var bytes = [UInt8](repeating: 0, count: 29)
        bytes[0] = 0xD1
        bytes[1] = 0x01
        func put24(_ val: Int32, at idx: Int) {
            let v = UInt32(bitPattern: val)
            bytes[idx] = UInt8((v >> 16) & 0xFF)
            bytes[idx + 1] = UInt8((v >> 8) & 0xFF)
            bytes[idx + 2] = UInt8(v & 0xFF)
        }
        put24(Int32(pan * 32768.0), at: 2)
        put24(Int32(tilt * 32768.0), at: 5)
        put24(Int32(roll * 32768.0), at: 8)
        put24(Int32(x * 64000.0), at: 11)
        put24(Int32(y * 64000.0), at: 14)
        put24(Int32(z * 64000.0), at: 17)
        let sum = bytes[0..<28].reduce(0) { $0 + Int($1) }
        bytes[28] = UInt8((0x40 - sum) & 0xFF)
        return Data(bytes)
    }
}
