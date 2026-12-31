use super::{Format, Output};
use alsa::{
    Direction, ValueOr,
    pcm::{Access, Format as Encoding, HwParams, PCM},
};
use std::io;

#[derive(Debug)]
pub struct Device {
    name: String,
    buffer_ms: u32,
}

impl Device {
    pub fn new(name: &str) -> io::Result<Self> {
        if name != "null"
            && !name
                .strip_prefix("hw:")
                .is_some_and(|s| !s.trim().is_empty())
        {
            return Err(io::Error::other(
                "set AUDIOOS_DEVICE to hw:CARD=...,DEV=... or null (test only)",
            ));
        }
        Ok(Self {
            name: name.into(),
            buffer_ms: 80,
        })
    }

    /// Longer output buffering is opt-in. Do not silently negotiate down
    /// when the caller is relying on the extra time to absorb scheduling delays.
    pub fn with_buffer_ms(mut self, ms: u32) -> io::Result<Self> {
        if !matches!(ms, 80 | 500) {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "expected an ALSA buffer of 80 or 500 ms",
            ));
        }
        self.buffer_ms = ms;
        Ok(self)
    }

    pub(crate) fn open(&self, format: Format) -> io::Result<Local> {
        let pcm = PCM::new(&self.name, Direction::Playback, false).map_err(io::Error::other)?;
        configure(&pcm, format, self.buffer_ms).map_err(io::Error::other)?;
        let applied = pcm
            .hw_params_current()
            .and_then(|params| params.get_rate())
            .map_err(io::Error::other)?;
        if format.rate != applied {
            return Err(io::Error::other("device changed the source sample rate"));
        }
        Ok(Local {
            pcm,
            width: format.frame_bytes(),
        })
    }
}

fn configure(pcm: &PCM, format: Format, buffer_ms: u32) -> alsa::Result<()> {
    let hw = HwParams::any(pcm)?;
    hw.set_access(Access::RWInterleaved)?;
    hw.set_channels(2)?;
    hw.set_rate_resample(false)?;
    hw.set_rate(format.rate, ValueOr::Nearest)?;
    hw.set_format(match format.bits {
        16 => Encoding::S16LE,
        24 => Encoding::S243LE,
        32 => Encoding::S32LE,
        _ => unreachable!("validated format"),
    })?;
    // Only the buffering times are negotiable, never the source rate or format.
    hw.set_period_time_near(10_000, ValueOr::Nearest)?;
    if buffer_ms == 80 {
        hw.set_buffer_time_near(80_000, ValueOr::Nearest)?;
    } else {
        hw.set_buffer_time(buffer_ms * 1000, ValueOr::Nearest)?;
    }
    pcm.hw_params(&hw)?;
    if buffer_ms != 80 {
        let sw = pcm.sw_params_current()?;
        sw.set_start_threshold(pcm.hw_params_current()?.get_buffer_size()?)?;
        pcm.sw_params(&sw)?;
    }
    Ok(())
}

pub(crate) struct Local {
    pcm: PCM,
    width: usize,
}

impl Output for Local {
    fn write_frames(&mut self, mut data: &[u8]) -> io::Result<()> {
        if !data.len().is_multiple_of(self.width) {
            return Err(io::Error::other("incomplete PCM frame"));
        }
        let io = self.pcm.io_bytes();
        while !data.is_empty() {
            let written = io.writei(data).map_err(io::Error::other)?;
            if written == 0 {
                return Err(io::ErrorKind::WriteZero.into());
            }
            data = &data[written * self.width..];
        }
        Ok(())
    }

    fn finish(&mut self) -> io::Result<()> {
        self.pcm.drain().map_err(io::Error::other)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn no_implicit_mixer_or_format_conversion() {
        for name in ["default", "hw:", "plughw:0", "pulse", ""] {
            assert!(Device::new(name).is_err());
        }
        assert!(Device::new("hw:CARD=USB,DEV=0").is_ok());
    }

    #[test]
    fn larger_output_queue_is_explicit_and_bounded() {
        assert_eq!(Device::new("null").unwrap().buffer_ms, 80);
        for invalid in [0, 79, 81, 499, 501, u32::MAX] {
            assert!(
                Device::new("null")
                    .unwrap()
                    .with_buffer_ms(invalid)
                    .is_err()
            );
        }
        let device = Device::new("null").unwrap().with_buffer_ms(500).unwrap();
        let mut sink = device
            .open(Format {
                rate: 48000,
                bits: 16,
            })
            .unwrap();
        assert_eq!(
            sink.pcm
                .hw_params_current()
                .unwrap()
                .get_buffer_size()
                .unwrap(),
            24000
        );
        assert_eq!(
            sink.pcm
                .sw_params_current()
                .unwrap()
                .get_start_threshold()
                .unwrap(),
            24000
        );
        // Tracks shorter than the start threshold must also drain.
        sink.write_frames(&[0; 240]).unwrap();
        sink.finish().unwrap();
    }

    #[test]
    fn write_stereo_frames_to_virtual_alsa() {
        for bits in [16, 24, 32] {
            let mut sink = Device::new("null")
                .unwrap()
                .open(Format { rate: 44100, bits })
                .unwrap();
            assert!(sink.write_frames(&[0]).is_err());
            sink.write_frames(&[0; 240]).unwrap();
            sink.finish().unwrap();
        }
    }
}
