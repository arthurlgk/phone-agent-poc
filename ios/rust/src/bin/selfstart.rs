//! Mac test CLI.
//!   selfstart pair-host <out.plist> [--pinless]   advertise as a pairable host, wait for the phone
//!   selfstart probe <rpf> <ip:port>                tunnel + RSD + device name + DDI check
//!   selfstart run <rpf> <ip:port> <bundle>         start the runner and keep it running
use std::net::Ipv4Addr;
use idevice::remote_pairing::{PAIRABLE_HOST_SERVICE_TYPE, PairableHost, PairableHostInfo, RpPairingFile, RpPairingSocket};
use mdns_sd::{ServiceDaemon, ServiceInfo};
use selfstart::Log;

#[tokio::main]
async fn main() {
    let a: Vec<String> = std::env::args().collect();
    let log = Log(None);
    match a.get(1).map(|s| s.as_str()) {
        Some("pair-host") => {
            let out = &a[2];
            let listener = tokio::net::TcpListener::bind((Ipv4Addr::UNSPECIFIED, 0)).await.unwrap();
            let port = listener.local_addr().unwrap().port();
            let name = "Phone Agent Mac test";
            let mut pf = RpPairingFile::generate(name);
            let mut info = PairableHostInfo::generate(name, "Mac17,7");
            info.allows_pinless_pairing = a.iter().any(|x| x == "--pinless");
            let sid = pf.identifier.clone();
            let mdns = ServiceDaemon::new().unwrap();
            mdns.set_service_name_len_max(30).unwrap();
            let txt = info.mdns_txt_records(&sid);
            let props: Vec<(&str, &str)> = txt.iter().map(|(k, v)| (k.as_str(), v.as_str())).collect();
            let si = ServiceInfo::new(PAIRABLE_HOST_SERVICE_TYPE, &sid, &format!("idevice-{}.local.", &sid[..8]), "", port, &props[..]).unwrap().enable_addr_auto();
            mdns.register(si).unwrap();
            println!("advertising as \"{name}\" on port {port}; waiting for the phone");
            let (s, peer) = listener.accept().await.unwrap();
            println!("phone connected from {peer}");
            let mut host = PairableHost::new(RpPairingSocket::new_device(s), info);
            let dev = host.accept(&mut pf, |pin| async move { println!("\n  CODE: {pin}\n") }).await.expect("pairing failed");
            pf.write_to_file(out).await.unwrap();
            println!("paired with {} ({}); file {out}", dev.name, dev.model);
            let _ = mdns.shutdown();
        }
        Some("probe") => {
            let (mut h, mut hs) = selfstart::open_tunnel(&a[2], a[3].parse().unwrap(), &log).await.expect("tunnel");
            println!("{}", selfstart::device_name(&hs));
            println!("ddi mounted: {:?}", selfstart::check_ddi(&mut h, &mut hs, &log).await);
        }
        Some("run") => {
            let r = selfstart::start_runner(&a[2], a[3].parse().unwrap(), &a[4], &log).await;
            println!("ended: {r:?}");
        }
        _ => eprintln!("usage: pair-host <out> [--pinless] | probe <rpf> <ip:port> | run <rpf> <ip:port> <bundle>"),
    }
}
