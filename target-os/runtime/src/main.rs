//! A single Host streams PCM. No HTTP server, queue, catalog or decoder on the Target.
use audioos_audio_output::{Device, receive};
use std::env;
use std::{
    io::{self, Read, Write},
    net::{IpAddr, SocketAddr, TcpListener, TcpStream},
    time::Duration,
};

// The legacy diagnostic only runs on loopback when no DAC is configured.
fn probe(mut reader: impl Read) -> io::Result<u64> {
    const LIMIT: u64 = 4096;
    let count = io::copy(&mut reader.by_ref().take(LIMIT + 1), &mut io::sink())?;
    if count != LIMIT {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "expected one 4096-byte probe",
        ));
    }
    Ok(count)
}

fn diagnostic(mut socket: TcpStream) -> io::Result<()> {
    socket.set_read_timeout(Some(Duration::from_secs(2)))?;
    socket.set_write_timeout(Some(Duration::from_secs(2)))?;
    let count = probe(&socket)?;
    socket.write_all(&count.to_be_bytes())
}

fn main() -> io::Result<()> {
    let bind: SocketAddr = env::var("AUDIOOS_LISTEN")
        .unwrap_or_else(|_| "127.0.0.1:8788".into())
        .parse()
        .map_err(io::Error::other)?;
    let device = env::var("AUDIOOS_DEVICE")
        .ok()
        .map(|value| Device::new(&value))
        .transpose()?;
    let host: IpAddr = if bind.ip().is_loopback() {
        bind.ip()
    } else {
        if bind.ip().is_unspecified() || device.is_none() {
            return Err(io::Error::other(
                "set a specific AUDIOOS_LISTEN address and AUDIOOS_DEVICE",
            ));
        }
        env::var("AUDIOOS_HOST_IP")
            .map_err(|_| io::Error::other("set AUDIOOS_HOST_IP"))?
            .parse()
            .map_err(io::Error::other)?
    };
    let listener = TcpListener::bind(bind)?;
    let mode = if device.is_some() {
        "PCM"
    } else {
        "probe only"
    };
    println!(
        "AudioOS Target • {mode} on {} from {host}",
        listener.local_addr()?
    );
    for connection in listener.incoming() {
        let socket = connection?;
        if socket.peer_addr()?.ip() != host {
            continue;
        }
        let result = match &device {
            Some(dac) => receive(socket, dac),
            None => diagnostic(socket),
        };
        if let Err(error) = result {
            eprintln!("Target stream ended: {error}");
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_one_block() {
        assert_eq!(probe(&[0_u8; 4096][..]).unwrap(), 4096);
    }

    #[test]
    fn rejects_truncated_and_oversized_input() {
        for len in [0, 4095, 4097] {
            let error = probe(io::repeat(0).take(len)).unwrap_err();
            assert_eq!(error.kind(), io::ErrorKind::InvalidData);
        }
    }
}
