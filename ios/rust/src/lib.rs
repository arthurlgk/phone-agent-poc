//! On-phone starter for the XCTest runner (probe).
//! Flow: RPPairing file -> pair-verify on the phone's _remotepairing._tcp port ->
//! TLS-PSK tunnel -> userspace TCP -> RSD -> installation proxy (runner paths) ->
//! testmanagerd + dtservicehub -> launch the runner. Same code runs on the Mac (test)
//! and inside the iOS app (static library, C ABI below).

use std::ffi::{CStr, c_char};
use std::net::SocketAddr;

use idevice::IdeviceError;
use idevice::remote_pairing::{RemotePairingClient, RpPairingFile, RpPairingSocket, connect_tls_psk_tunnel_native};
use idevice::services::dvt::xctest::{TestConfig, listener::XCUITestListener, run_over_rsd};
use idevice::services::installation_proxy::InstallationProxyClient;
use idevice::services::rsd::RsdHandshake;
use idevice::RsdService;

pub type LogFn = extern "C" fn(*const c_char);

pub struct Log(pub Option<LogFn>);
impl Log {
    pub fn say(&self, s: &str) {
        match self.0 {
            Some(f) => { let c = std::ffi::CString::new(s.replace('\0', "")).unwrap(); f(c.as_ptr()) }
            None => println!("{s}"),
        }
    }
}

struct L<'a>(&'a Log);
impl XCUITestListener for L<'_> {
    async fn test_runner_ready_with_capabilities(&mut self) -> Result<(), IdeviceError> { self.0.say("runner ready"); Ok(()) }
    async fn did_begin_executing_test_plan(&mut self) -> Result<(), IdeviceError> { self.0.say("test plan started"); Ok(()) }
    async fn did_finish_executing_test_plan(&mut self) -> Result<(), IdeviceError> { self.0.say("test plan finished"); Ok(()) }
    async fn test_case_did_start(&mut self, c: &str, m: &str) -> Result<(), IdeviceError> { self.0.say(&format!("case start {c}/{m}")); Ok(()) }
    async fn did_fail_to_bootstrap(&mut self, d: &str) -> Result<(), IdeviceError> { self.0.say(&format!("bootstrap failed: {d}")); Ok(()) }
    async fn initialization_for_ui_testing_did_fail(&mut self, d: &str) -> Result<(), IdeviceError> { self.0.say(&format!("ui testing init failed: {d}")); Ok(()) }
}

/// Opens the RSD tunnel with a stored pairing file.
pub async fn open_tunnel(rpf_path: &str, addr: SocketAddr, log: &Log)
    -> Result<(idevice::tcp::handle::AdapterHandle, RsdHandshake), IdeviceError> {
    let mut rpf = RpPairingFile::read_from_file(rpf_path).await?;
    let t = std::time::Instant::now();
    let stream = tokio::net::TcpStream::connect(addr).await
        .map_err(|e| IdeviceError::InternalError(format!("connect {addr}: {e}")))?;
    log.say(&format!("tcp connected to {addr} from {:?} ({} ms)", stream.local_addr().ok(), t.elapsed().as_millis()));
    let mut rpc = RemotePairingClient::new(RpPairingSocket::new(stream), "selfstart");
    rpc.connect(&mut rpf, async || String::new()).await?;
    log.say(&format!("pair-verify ok ({} ms)", t.elapsed().as_millis()));
    let port = rpc.create_tcp_listener().await?;
    let mut taddr = addr; taddr.set_port(port);
    let ts = tokio::net::TcpStream::connect(taddr).await
        .map_err(|e| IdeviceError::InternalError(format!("tunnel connect: {e}")))?;
    let tunnel = connect_tls_psk_tunnel_native(ts, rpc.encryption_key()).await?;
    let ci = tunnel.info.client_address.parse().map_err(|e| IdeviceError::InternalError(format!("{e}")))?;
    let si = tunnel.info.server_address.parse().map_err(|e| IdeviceError::InternalError(format!("{e}")))?;
    let mtu = tunnel.info.mtu as usize; let rsd_port = tunnel.info.server_rsd_port;
    let mut adapter = idevice::tcp::adapter::Adapter::new(Box::new(tunnel.into_inner()), ci, si);
    adapter.set_mss(mtu.min(8192) - 60);
    let mut handle = adapter.to_async_handle();
    let rs = handle.connect(rsd_port).await.map_err(|e| IdeviceError::InternalError(format!("{e}")))?;
    let hs = RsdHandshake::new(rs).await?;
    log.say(&format!("tunnel + RSD ok: {} services ({} ms)", hs.services.len(), t.elapsed().as_millis()));
    Ok((handle, hs))
}

pub fn device_name(hs: &RsdHandshake) -> String {
    for k in ["DeviceName", "ProductType", "OSVersion"] {
        if let Some(v) = hs.properties.get(k).and_then(|v| v.as_string()) { return format!("{k}={v}"); }
    }
    format!("{:?}", hs.properties.keys().collect::<Vec<_>>())
}

fn ios_major(hs: &RsdHandshake) -> u8 {
    hs.properties.get("OSVersion").and_then(|v| v.as_string())
        .and_then(|s| s.split('.').next()?.parse().ok()).unwrap_or(27)
}

pub async fn check_ddi(handle: &mut idevice::tcp::handle::AdapterHandle, hs: &mut RsdHandshake, log: &Log) -> Result<bool, IdeviceError> {
    let mut m = idevice::services::mobile_image_mounter::ImageMounter::connect_rsd(handle, hs).await?;
    let imgs = m.copy_devices().await?;
    log.say(&format!("mounted images: {}", imgs.len()));
    Ok(!imgs.is_empty())
}

/// Logs one "APP<tab>name<tab>bundle id" line for each app that the home screen shows.
async fn list_apps(ip: &mut InstallationProxyClient, log: &Log) -> Result<(), IdeviceError> {
    let keys = ["CFBundleIdentifier", "CFBundleDisplayName", "CFBundleName", "SBAppTags"];
    let mut opts = plist::Dictionary::new();
    opts.insert("ApplicationType".into(), "Any".into());
    opts.insert("ReturnAttributes".into(), plist::Value::Array(keys.iter().map(|k| (*k).into()).collect()));
    for app in ip.browse(Some(plist::Value::Dictionary(opts))).await? {
        let Some(d) = app.as_dictionary() else { continue };
        let s = |k: &str| d.get(k).and_then(|v| v.as_string()).unwrap_or("").replace(['\t', '\n'], " ");
        let hidden = d.get("SBAppTags").and_then(|v| v.as_array())
            .is_some_and(|a| a.iter().any(|t| t.as_string() == Some("hidden")));
        if hidden { continue }
        let (display, name) = (s("CFBundleDisplayName"), s("CFBundleName"));
        for n in [&display, &name] {
            if !n.is_empty() { log.say(&format!("APP\t{n}\t{}", s("CFBundleIdentifier"))); }
        }
    }
    Ok(())
}

pub async fn start_runner(rpf_path: &str, addr: SocketAddr, bundle: &str, log: &Log) -> Result<(), IdeviceError> {
    let (mut handle, mut hs) = open_tunnel(rpf_path, addr, log).await?;
    log.say(&device_name(&hs));
    let _ = check_ddi(&mut handle, &mut hs, log).await.map_err(|e| log.say(&format!("ddi check error: {e}")));
    let mut ip = InstallationProxyClient::connect_rsd(&mut handle, &mut hs).await?;
    if let Err(e) = list_apps(&mut ip, log).await { log.say(&format!("app list error: {e}")); }
    let cfg = TestConfig::from_installation_proxy(&mut ip, bundle, None).await?;
    log.say("runner found; launching");
    run_over_rsd(handle, &hs, cfg, ios_major(&hs), &mut L(log), None).await
}

fn cs(p: *const c_char) -> String { unsafe { CStr::from_ptr(p) }.to_string_lossy().into_owned() }

/// C ABI for the iOS app. Blocks while the runner runs. Returns 0 on clean end, 1 on error.
#[unsafe(no_mangle)]
pub extern "C" fn selfstart_run(rpf_path: *const c_char, addr: *const c_char, bundle: *const c_char, log: Option<LogFn>) -> i32 {
    let log = Log(log);
    let (p, a, b) = (cs(rpf_path), cs(addr), cs(bundle));
    let Ok(a) = a.parse::<SocketAddr>() else { log.say("bad address"); return 1 };
    let rt = tokio::runtime::Builder::new_multi_thread().enable_all().build().unwrap();
    match rt.block_on(start_runner(&p, a, &b, &log)) {
        Ok(()) => 0,
        Err(e) => { log.say(&format!("error: {e:?}")); 1 }
    }
}

/// C ABI: tunnel + RSD only; logs the device name. Returns 0 on success.
#[unsafe(no_mangle)]
pub extern "C" fn selfstart_probe(rpf_path: *const c_char, addr: *const c_char, log: Option<LogFn>) -> i32 {
    let log = Log(log);
    let (p, a) = (cs(rpf_path), cs(addr));
    let Ok(a) = a.parse::<SocketAddr>() else { log.say("bad address"); return 1 };
    let rt = tokio::runtime::Builder::new_multi_thread().enable_all().build().unwrap();
    match rt.block_on(async {
        let (mut h, mut hs) = open_tunnel(&p, a, &log).await?;
        log.say(&device_name(&hs));
        check_ddi(&mut h, &mut hs, &log).await
    }) {
        Ok(_) => 0,
        Err(e) => { log.say(&format!("error: {e:?}")); 1 }
    }
}

use idevice::remote_pairing::{PairableHost, PairableHostInfo};

// ---- Pairing as a "pairable host" (iOS 27 device-started pairing), for the app. ----
// Swift advertises the Bonjour service (NetService) with the TXT records from
// selfstart_pair_prepare; Rust owns the TCP listener and the pairing exchange.

use std::sync::Mutex;
static PAIR: Mutex<Option<(std::net::TcpListener, RpPairingFile, PairableHostInfo)>> = Mutex::new(None);
static PREP: Mutex<Option<std::ffi::CString>> = Mutex::new(None);

/// Binds a listener and returns JSON: {"port":N,"identifier":"...","txt":{...}}. Pointer valid until next call.
#[unsafe(no_mangle)]
pub extern "C" fn selfstart_pair_prepare(name: *const c_char, pinless: i32) -> *const c_char {
    let name = cs(name);
    // "::" takes IPv4 too on Apple systems; iOS may connect to itself over IPv6.
    let l = std::net::TcpListener::bind(("::", 0)).or_else(|_| std::net::TcpListener::bind(("0.0.0.0", 0))).unwrap();
    let port = l.local_addr().unwrap().port();
    let pf = RpPairingFile::generate(&name);
    let mut info = PairableHostInfo::generate(&name, "Mac17,7");
    info.allows_pinless_pairing = pinless != 0;
    let id = pf.identifier.clone();
    let txt: Vec<String> = info.mdns_txt_records(&id).into_iter()
        .map(|(k, v)| format!("\"{k}\":\"{}\"", v.replace('"', "\\\""))).collect();
    let json = format!("{{\"port\":{port},\"identifier\":\"{id}\",\"txt\":{{{}}}}}", txt.join(","));
    *PAIR.lock().unwrap() = Some((l, pf, info));
    let c = std::ffi::CString::new(json).unwrap();
    let p = c.as_ptr();
    *PREP.lock().unwrap() = Some(c);
    p
}

/// Waits for the phone to connect and pair. The code to type is logged as "CODE: nnnnnn".
/// Writes the pairing file to out_path. Returns 0 on success.
#[unsafe(no_mangle)]
pub extern "C" fn selfstart_pair_accept(out_path: *const c_char, log: Option<LogFn>) -> i32 {
    let log = Log(log);
    let out = cs(out_path);
    let Some((l, mut pf, info)) = PAIR.lock().unwrap().take() else { log.say("call prepare first"); return 1 };
    let rt = tokio::runtime::Builder::new_multi_thread().enable_all().build().unwrap();
    let r: Result<String, IdeviceError> = rt.block_on(async {
        l.set_nonblocking(true).ok();
        let l = tokio::net::TcpListener::from_std(l).map_err(|e| IdeviceError::InternalError(format!("{e}")))?;
        log.say("waiting for the phone to connect");
        let (s, peer) = l.accept().await.map_err(|e| IdeviceError::InternalError(format!("{e}")))?;
        log.say(&format!("phone connected from {peer}"));
        let mut host = PairableHost::new(RpPairingSocket::new_device(s), info);
        let dev = host.accept(&mut pf, |pin| { let m = format!("CODE: {pin}"); log.say(&m); async move {} }).await?;
        pf.write_to_file(&out).await?;
        Ok(format!("paired with {} ({})", dev.name, dev.model))
    });
    match r { Ok(m) => { log.say(&m); 0 } Err(e) => { log.say(&format!("pairing error: {e:?}")); 1 } }
}
