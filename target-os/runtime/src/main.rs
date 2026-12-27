//! Loopback-only receiving check. No audio is rendered and no player state lives here.
use std::{
    io::{self, Read, Write},
    net::{Ipv4Addr, TcpListener},
    time::Duration,
};

// This bounded diagnostic checks the package boundary, not a future PCM/DSD protocol.
fn receive(mut reader: impl Read) -> io::Result<u64> {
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

fn main() -> io::Result<()> {
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 8788))?;
    println!("AudioOS Target • null sink on {}", listener.local_addr()?);
    for connection in listener.incoming() {
        let mut socket = connection?;
        socket.set_read_timeout(Some(Duration::from_secs(2)))?;
        socket.set_write_timeout(Some(Duration::from_secs(2)))?;
        if let Err(error) = receive(&socket).and_then(|n| socket.write_all(&n.to_be_bytes())) {
            eprintln!("Rejected diagnostic transfer: {error}");
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_one_block() {
        assert_eq!(receive(&[0_u8; 4096][..]).unwrap(), 4096);
    }

    #[test]
    fn rejects_truncated_and_oversized_input() {
        for len in [0, 4095, 4097] {
            let error = receive(io::repeat(0).take(len)).unwrap_err();
            assert_eq!(error.kind(), io::ErrorKind::InvalidData);
        }
    }
}
