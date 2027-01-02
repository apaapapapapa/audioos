//! One stereo PCM output path shared by the standalone Host and the Target.
#[cfg(feature = "alsa")]
mod device;
mod wire;

#[cfg(feature = "alsa")]
pub use device::Device;
use std::{io, net::SocketAddr};
use wire::Sender;
#[cfg(feature = "alsa")]
pub use wire::receive;

#[derive(Clone, Copy, Debug)]
pub struct Format {
    pub rate: u32,
    pub bits: u16,
}

impl Format {
    pub fn validate(self) -> io::Result<Self> {
        if !(8000..=768000).contains(&self.rate) || !matches!(self.bits, 16 | 24 | 32) {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "unsupported PCM format",
            ));
        }
        Ok(self)
    }

    pub fn frame_bytes(self) -> usize {
        usize::from(self.bits / 8) * 2
    }

    // About 20 ms of stereo frames, with a hard 64 KiB limit per transfer.
    pub fn block_frames(self) -> usize {
        (self.rate as usize / 50).clamp(1, 8192)
    }
}

pub enum Route {
    #[cfg(feature = "alsa")]
    Local(Device),
    Remote(SocketAddr),
}

pub trait Output: Send {
    /// Submit a block. The caller must finish the stream to drain queued writes.
    fn write_frames(&mut self, data: &[u8]) -> io::Result<()>;
    /// Submitted frames whose acceptance has not been confirmed yet.
    fn pending_frames(&self) -> usize {
        0
    }
    /// Confirm the last submission without draining or closing the sink.
    fn confirm_pending(&mut self) -> io::Result<()> {
        Ok(())
    }
    fn finish(&mut self) -> io::Result<()>;
}

impl Route {
    pub fn open(&self, format: Format) -> io::Result<Box<dyn Output>> {
        match self {
            #[cfg(feature = "alsa")]
            Self::Local(device) => Ok(Box::new(device.open(format.validate()?)?)),
            Self::Remote(addr) => Ok(Box::new(Sender::connect(*addr, format.validate()?)?)),
        }
    }
}
