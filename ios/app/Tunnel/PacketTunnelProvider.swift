import NetworkExtension

/// Local-only loopback tunnel. Only 10.7.0.1 is routed here. Each packet goes back to
/// this phone with source and destination swapped, so the phone sees a peer at 10.7.0.1.
/// No packet leaves the device and no DNS or other traffic is touched.
final class PacketTunnelProvider: NEPacketTunnelProvider {
    override func startTunnel(options: [String: NSObject]?, completionHandler: @escaping (Error?) -> Void) {
        let s = NEPacketTunnelNetworkSettings(tunnelRemoteAddress: "10.7.0.1")
        let v4 = NEIPv4Settings(addresses: ["10.7.0.2"], subnetMasks: ["255.255.255.255"])
        v4.includedRoutes = [NEIPv4Route(destinationAddress: "10.7.0.1", subnetMask: "255.255.255.255")]
        v4.excludedRoutes = []
        s.ipv4Settings = v4
        s.mtu = 1500
        setTunnelNetworkSettings(s) { error in
            completionHandler(error)
            if error == nil { self.pump() }
        }
    }

    private func pump() {
        packetFlow.readPackets { [weak self] packets, protocols in
            guard let self else { return }
            var out: [Data] = [], protos: [NSNumber] = []
            for (p, proto) in zip(packets, protocols) where p.count >= 20 && p[p.startIndex] >> 4 == 4 {
                // Swapping the two addresses does not change the IP, TCP or UDP checksums.
                var b = [UInt8](p)
                for i in 0..<4 { b.swapAt(12 + i, 16 + i) }
                out.append(Data(b)); protos.append(proto)
            }
            self.packetFlow.writePackets(out, withProtocols: protos)
            self.pump()
        }
    }

    /// The app asks "are you there?" before it uses a tunnel that iOS reports as connected.
    override func handleAppMessage(_ messageData: Data, completionHandler: ((Data?) -> Void)?) {
        completionHandler?(Data("ok".utf8))
    }

    override func stopTunnel(with reason: NEProviderStopReason, completionHandler: @escaping () -> Void) { completionHandler() }
}
