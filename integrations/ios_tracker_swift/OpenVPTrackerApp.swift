import SwiftUI
import ARKit
import Network

@main
struct OpenVPTrackerApp: App {
    var body: some Scene {
        WindowGroup {
            ContentView()
        }
    }
}

final class ARTrackerSession: NSObject, ObservableObject, ARSessionDelegate {
    private let session = ARSession()
    private var connection: NWConnection?
    @Published var status = "Idle"
    @Published var hostIP = "192.168.1.100"
    private var seq: UInt16 = 1

    func start(host: String) {
        hostIP = host
        connection = NWConnection(host: NWEndpoint.Host(host), port: 55550, using: .udp)
        connection?.start(queue: .global(qos: .userInteractive))

        let config = ARWorldTrackingConfiguration()
        config.worldAlignment = .gravity
        if ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth) {
            config.frameSemantics.insert(.sceneDepth)
        }
        session.delegate = self
        session.run(config)
        status = "Streaming 60Hz -> \(host):55550"
    }

    func session(_ session: ARSession, didUpdate frame: ARFrame) {
        let t = frame.camera.transform
        // ARKit: X right, Y up, Z backward -> OpenTrackIO: X right, Y forward, Z up
        let x = Double(t.columns.3.x)
        let y = Double(-t.columns.3.z)
        let z = Double(t.columns.3.y)
        let euler = frame.camera.eulerAngles
        let pan = Double(euler.y) * 180.0 / .pi
        let tilt = Double(euler.x) * 180.0 / .pi
        let roll = Double(euler.z) * 180.0 / .pi

        let json = """
        {"translation":{"x":\(x),"y":\(y),"z":\(z)},"rotation":{"pan":\(pan),"tilt":\(tilt),"roll":\(roll)}}
        """
        if let data = json.data(using: .utf8) {
            connection?.send(content: data, completion: .idempotent)
        }
        seq = seq &+ 1
    }
}

struct ContentView: View {
    @StateObject private var tracker = ARTrackerSession()
    @State private var ip = "192.168.1.100"

    var body: some View {
        VStack(spacing: 20) {
            Text("VirtualQ iPhone 17 Pro Tracker").font(.title2).bold()
            TextField("PC LAN IP", text: $ip).textFieldStyle(.roundedBorder).padding(.horizontal)
            Button("Start 60Hz ARKit + LiDAR Stream") {
                tracker.start(host: ip)
            }.buttonStyle(.borderedProminent)
            Text(tracker.status).font(.footnote)
        }.padding()
    }
}
