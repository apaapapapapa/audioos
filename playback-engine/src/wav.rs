//! Bounded RIFF reader. PCM bytes pass straight through to the selected sink.
use std::io::{self, Read, Seek, SeekFrom};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Wave {
    pub rate: u32,
    pub bits: u16,
    pub frames: u64,
    start: u64,
}

fn invalid() -> io::Error {
    io::Error::new(
        io::ErrorKind::InvalidData,
        "expected stereo PCM WAV (16/24/32-bit LE)",
    )
}

impl Wave {
    pub fn read(source: &mut (impl Read + Seek)) -> io::Result<Self> {
        let len = source.seek(SeekFrom::End(0))?;
        source.rewind()?;
        let mut riff = [0; 12];
        source.read_exact(&mut riff)?;
        let end = u64::from(u32::from_le_bytes(riff[4..8].try_into().unwrap())) + 8;
        if &riff[..4] != b"RIFF" || &riff[8..] != b"WAVE" || end > len {
            return Err(invalid());
        }
        let mut spec = None;
        let mut pos = 12;
        while pos + 8 <= end {
            source.seek(SeekFrom::Start(pos))?;
            let mut header = [0; 8];
            source.read_exact(&mut header)?;
            let size = u64::from(u32::from_le_bytes(header[4..].try_into().unwrap()));
            let start = pos + 8;
            pos = start + size + (size & 1);
            if pos > end {
                return Err(invalid());
            }
            match &header[..4] {
                b"fmt " => {
                    if size < 16 || spec.is_some() {
                        return Err(invalid());
                    }
                    let mut fmt = [0; 16];
                    source.read_exact(&mut fmt)?;
                    let rate = u32::from_le_bytes(fmt[4..8].try_into().unwrap());
                    let byte_rate = u32::from_le_bytes(fmt[8..12].try_into().unwrap());
                    let width = u16::from_le_bytes([fmt[12], fmt[13]]);
                    let bits = u16::from_le_bytes([fmt[14], fmt[15]]);
                    if fmt[..4] != [1, 0, 2, 0]
                        || !(8000..=768000).contains(&rate)
                        || !matches!(bits, 16 | 24 | 32)
                        || width != bits / 4
                        || byte_rate != rate * u32::from(width)
                    {
                        return Err(invalid());
                    }
                    spec = Some((rate, bits, u64::from(width)));
                }
                b"data" => {
                    let (rate, bits, width) = spec.ok_or_else(invalid)?;
                    if size == 0 || !size.is_multiple_of(width) {
                        return Err(invalid());
                    }
                    return Ok(Self {
                        rate,
                        bits,
                        frames: size / width,
                        start,
                    });
                }
                _ => {}
            }
        }
        Err(invalid())
    }

    pub fn seek_frame(self, file: &mut impl Seek, frame: u64) -> io::Result<()> {
        if frame > self.frames {
            return Err(invalid());
        }
        file.seek(SeekFrom::Start(
            self.start + frame * u64::from(self.bits / 4),
        ))?;
        Ok(())
    }

    pub fn pcm_bytes(self) -> u64 {
        self.frames * u64::from(self.bits / 4)
    }

    pub fn duration_ms(self) -> u64 {
        (self.frames * 1000).div_ceil(u64::from(self.rate))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    const FILE: &[u8] = b"RIFF6\0\0\0WAVEJUNK\x01\0\0\0X\0fmt \x10\0\0\0\x01\0\x02\0\x80\xbb\0\0\0\xee\x02\0\x04\0\x10\0data\x08\0\0\0abcdefgh";

    #[test]
    fn skips_padded_chunks_and_seeks_only_whole_frames() {
        let mut input = Cursor::new(FILE);
        let wave = Wave::read(&mut input).unwrap();
        assert_eq!((wave.rate, wave.frames, wave.duration_ms()), (48000, 2, 1));
        assert_eq!(wave.pcm_bytes(), 8);
        wave.seek_frame(&mut input, 1).unwrap();
        let mut remaining = Vec::new();
        input.read_to_end(&mut remaining).unwrap();
        assert_eq!(remaining, b"efgh");
        assert!(wave.seek_frame(&mut input, 3).is_err());
    }

    #[test]
    fn rejects_truncation_float_mono_and_partial_frames() {
        for length in 0..FILE.len() {
            assert!(Wave::read(&mut Cursor::new(&FILE[..length])).is_err());
        }
        for (offset, value) in [(30, 3), (32, 1), (50, 7)] {
            let mut bytes = FILE.to_vec();
            bytes[offset] = value;
            assert!(Wave::read(&mut Cursor::new(bytes)).is_err());
        }
    }
}
