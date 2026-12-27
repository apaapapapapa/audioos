//! Entry point for the Host OS user-space service.
mod api;
mod playback;
mod probe;

use audioos_audio_output::Route;
use std::{env, io, path::PathBuf};
use tokio::net::TcpListener;

fn route(mode: &str, device: Option<&str>, target: Option<&str>) -> io::Result<Route> {
    match mode {
        #[cfg(feature = "local-output")]
        "standalone" => {
            if target.is_some() {
                return Err(io::Error::other(
                    "AUDIOOS_TARGET_ADDR requires host-only mode",
                ));
            }
            Ok(Route::Local(audioos_audio_output::Device::new(
                device.unwrap_or(""),
            )?))
        }
        #[cfg(not(feature = "local-output"))]
        "standalone" => Err(io::Error::other("this build supports host-only mode only")),
        "host-only" => {
            if device.is_some() {
                return Err(io::Error::other("set AUDIOOS_DEVICE on the Target only"));
            }
            let addr = target
                .ok_or_else(|| io::Error::other("set AUDIOOS_TARGET_ADDR to IP:port"))?
                .parse::<std::net::SocketAddr>()
                .map_err(io::Error::other)?;
            if addr.ip().is_unspecified() || addr.port() == 0 {
                return Err(io::Error::other("invalid Target address"));
            }
            Ok(Route::Remote(addr))
        }
        _ => Err(io::Error::other(
            "AUDIOOS_MODE must be standalone or host-only",
        )),
    }
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> io::Result<()> {
    let args: Vec<_> = env::args_os().skip(1).collect();
    let (label, app) = if args.len() == 1 && args[0] == "--probe-target" {
        return probe::run();
    } else if args.len() == 1 && args[0] == "--demo" {
        ("silent demo", api::demo())
    } else {
        let default = if cfg!(feature = "local-output") {
            "standalone"
        } else {
            "host-only"
        };
        let mode = env::var("AUDIOOS_MODE").unwrap_or_else(|_| default.into());
        let output = route(
            &mode,
            env::var("AUDIOOS_DEVICE").ok().as_deref(),
            env::var("AUDIOOS_TARGET_ADDR").ok().as_deref(),
        )?;
        let paths = if let Some(list) = env::var_os("AUDIOOS_PLAYLIST") {
            if !args.is_empty() {
                return Err(io::Error::other("use WAV arguments or AUDIOOS_PLAYLIST"));
            }
            let file = PathBuf::from(list);
            let base = file.parent().unwrap_or_else(|| std::path::Path::new("."));
            std::fs::read_to_string(&file)?
                .lines()
                .filter(|s| !s.is_empty())
                .map(|s| base.join(s))
                .collect()
        } else {
            args.into_iter().map(PathBuf::from).collect()
        };
        let label = match output {
            #[cfg(feature = "local-output")]
            Route::Local(_) => "standalone",
            Route::Remote(_) => "host-only",
        };
        (label, api::live(label, output, paths)?)
    };
    let socket = TcpListener::bind("127.0.0.1:8787").await?;
    println!("AudioOS Host • {label} on http://{}", socket.local_addr()?);
    axum::serve(socket, app).await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn modes_never_fall_back_to_a_different_device() {
        assert!(route("standalone", None, None).is_err());
        assert!(route("standalone", Some("null"), Some("127.0.0.1:8788")).is_err());
        assert!(route("host-only", Some("hw:0"), Some("127.0.0.1:8788")).is_err());
        assert!(route("host-only", None, None).is_err());
        assert!(route("host-only", None, Some("bad-address")).is_err());
        assert!(route("typo", Some("hw:0"), None).is_err());
        assert!(matches!(
            route("host-only", None, Some("127.0.0.1:8788")),
            Ok(Route::Remote(_))
        ));
        #[cfg(feature = "local-output")]
        assert!(matches!(
            route("standalone", Some("hw:0"), None),
            Ok(Route::Local(_))
        ));
    }
}
