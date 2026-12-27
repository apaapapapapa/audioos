//! Opt-in packaging check. The regular Host never connects to this diagnostic port.
use std::{
    io::{self, Read, Write},
    net::{Ipv4Addr, Shutdown, TcpStream},
    time::Duration,
};

pub(super) fn run() -> io::Result<()> {
    let timeout = Duration::from_secs(2);
    let addr = (Ipv4Addr::LOCALHOST, 8788).into();
    let mut socket = TcpStream::connect_timeout(&addr, timeout)?;
    socket.set_read_timeout(Some(timeout))?;
    socket.set_write_timeout(Some(timeout))?;

    let block = [0_u8; 4096];
    socket.write_all(&block)?;
    socket.shutdown(Shutdown::Write)?;
    let mut response = [0; 8];
    socket.read_exact(&mut response)?;
    let received = u64::from_be_bytes(response);
    if received != block.len() as u64 {
        return Err(io::Error::other("Target byte count mismatch"));
    }
    println!("AudioOS Target • null sink received {received} bytes");
    Ok(())
}
