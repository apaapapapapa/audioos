//! One TCP connection per track or resume, with at most two blocks in flight.
//! A clean end drains the device. A disconnect interrupts it.
use super::{Format, Output};
use std::{
    io::{self, Read, Write},
    net::{SocketAddr, TcpStream},
    time::Duration,
};

const TIMEOUT: Duration = Duration::from_secs(3);
const MAGIC: &[u8; 4] = b"AOS1";
const ACK: u8 = 1;

fn configure(socket: &TcpStream) -> io::Result<()> {
    socket.set_read_timeout(Some(TIMEOUT))?;
    socket.set_write_timeout(Some(TIMEOUT))?;
    socket.set_nodelay(true)
}

pub struct Sender {
    socket: TcpStream,
    format: Format,
    pending: usize,
}

impl Sender {
    pub(crate) fn connect(addr: SocketAddr, format: Format) -> io::Result<Self> {
        let mut socket = TcpStream::connect_timeout(&addr, TIMEOUT)?;
        configure(&socket)?;
        socket.write_all(MAGIC)?;
        socket.write_all(&format.rate.to_be_bytes())?;
        socket.write_all(&format.bits.to_be_bytes())?;
        let mut sender = Self {
            socket,
            format,
            pending: 0,
        };
        sender.ack()?;
        Ok(sender)
    }

    fn ack(&mut self) -> io::Result<()> {
        let mut byte = [0];
        self.socket.read_exact(&mut byte)?;
        if byte[0] != ACK {
            return Err(io::Error::other("Target rejected playback"));
        }
        Ok(())
    }

    fn confirm_pending(&mut self) -> io::Result<()> {
        if self.pending != 0 {
            self.ack()?;
            self.pending = 0;
        }
        Ok(())
    }
}

impl Output for Sender {
    fn write_frames(&mut self, data: &[u8]) -> io::Result<()> {
        let width = self.format.frame_bytes();
        let frames = data.len() / width;
        if !data.len().is_multiple_of(width) || !(1..=self.format.block_frames()).contains(&frames)
        {
            return Err(io::Error::other("invalid PCM block"));
        }
        // AOS1 replies in order. Overlap the next transfer with the previous
        // ACK, but never allow a third block before the oldest ACK arrives.
        self.socket.write_all(&(frames as u16).to_be_bytes())?;
        self.socket.write_all(data)?;
        self.confirm_pending()?;
        self.pending = frames;
        Ok(())
    }

    fn pending_frames(&self) -> usize {
        self.pending
    }

    fn finish(&mut self) -> io::Result<()> {
        // The last PCM ACK and the device-drained ACK are distinct.
        self.confirm_pending()?;
        self.socket.write_all(&0u16.to_be_bytes())?;
        self.ack()
    }
}

#[cfg(feature = "alsa")]
pub fn receive(mut socket: TcpStream, device: &super::Device) -> io::Result<()> {
    configure(&socket)?;
    let mut header = [0; 10];
    socket.read_exact(&mut header)?;
    if &header[..4] != MAGIC {
        return Err(io::Error::other("unknown audio protocol"));
    }
    let format = Format {
        rate: u32::from_be_bytes(header[4..8].try_into().unwrap()),
        bits: u16::from_be_bytes(header[8..10].try_into().unwrap()),
    }
    .validate()?;
    let mut sink = device.open(format)?;
    socket.write_all(&[ACK])?;
    let mut buffer = vec![0; format.block_frames() * format.frame_bytes()];
    loop {
        let mut length = [0; 2];
        socket.read_exact(&mut length)?;
        let frames = usize::from(u16::from_be_bytes(length));
        if frames == 0 {
            sink.finish()?;
            return socket.write_all(&[ACK]);
        }
        let block = buffer
            .get_mut(..frames * format.frame_bytes())
            .ok_or_else(|| io::Error::other("oversized PCM block"))?;
        socket.read_exact(block)?;
        sink.write_frames(block)?;
        socket.write_all(&[ACK])?;
    }
}
