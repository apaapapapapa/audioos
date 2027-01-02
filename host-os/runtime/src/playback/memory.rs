//! Host-side PCM snapshots. The output device and AOS1 still receive the same blocks.
use super::{MAX_TRACKS, Recording};
use serde::{Deserialize, Serialize};
use std::{
    collections::HashMap,
    ffi::OsStr,
    fs::File,
    io::{self, Read},
    sync::Arc,
};

#[derive(Debug, Default, Copy, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum SourceMode {
    #[default]
    Streaming,
    Track,
    Album,
}

#[derive(Clone, Copy)]
pub struct Settings {
    pub mode: SourceMode,
    pub limit: usize,
    pub gapless: bool,
    pub pure: bool,
    pub prefetch: bool,
    pub lock_pcm: bool,
}

impl Settings {
    pub fn parse(
        mode: Option<&OsStr>,
        mib: Option<&OsStr>,
        gapless: Option<&OsStr>,
    ) -> io::Result<Self> {
        let mode = match mode.map(OsStr::to_str) {
            None | Some(Some("streaming")) => SourceMode::Streaming,
            Some(Some("track")) => SourceMode::Track,
            Some(Some("album")) => SourceMode::Album,
            _ => {
                return Err(io::Error::other(
                    "AUDIOOS_SOURCE_MODE must be streaming, track or album",
                ));
            }
        };
        let limit = mib
            .unwrap_or_else(|| OsStr::new("1024"))
            .to_str()
            .and_then(|s| s.parse::<usize>().ok())
            .and_then(|n| n.checked_mul(1024 * 1024))
            .filter(|&n| n > 0 && n <= isize::MAX as usize)
            .ok_or_else(|| io::Error::other("invalid AUDIOOS_MEMORY_MIB"))?;
        let gapless = match gapless.map(OsStr::to_str) {
            None | Some(Some("0")) => false,
            Some(Some("1")) => true,
            _ => return Err(io::Error::other("AUDIOOS_GAPLESS must be 0 or 1")),
        };
        Ok(Self {
            mode,
            limit,
            gapless,
            pure: false,
            prefetch: false,
            lock_pcm: false,
        })
    }

    pub fn options(mut self, standalone: bool) -> io::Result<Self> {
        fn flag(name: &str) -> io::Result<bool> {
            match std::env::var_os(name).as_deref().map(OsStr::to_str) {
                None | Some(Some("0")) => Ok(false),
                Some(Some("1")) => Ok(true),
                _ => Err(io::Error::other(format!("{name} must be 0 or 1"))),
            }
        }
        self.pure = flag("AUDIOOS_PURE_PLAYBACK")?;
        self.prefetch = flag("AUDIOOS_PREFETCH")?;
        self.lock_pcm = flag("AUDIOOS_LOCK_PCM")?;
        if self.album_only() && (!standalone || self.mode != SourceMode::Album) {
            return Err(io::Error::other(
                "Pure playback, prefetch and PCM locking require standalone album mode",
            ));
        }
        if self.prefetch && (self.pure || !super::hints::SUPPORTED) {
            return Err(io::Error::other(
                "prefetch requires x86-64 or ARM64 with Pure playback off",
            ));
        }
        Ok(self)
    }

    pub fn album_only(self) -> bool {
        self.pure || self.prefetch || self.lock_pcm
    }

    // Validate the entire queue before disturbing an active stream. Track mode
    // holds at most one recording. Repeated IDs share one copy in album mode.
    pub fn fits(self, queue: &[usize], library: &[Recording]) -> bool {
        if self.mode == SourceMode::Streaming {
            return true;
        }
        let mut remaining = self.limit as u64;
        for id in distinct(queue) {
            let size = library[id].wave.pcm_bytes();
            if size > remaining {
                return false;
            }
            if self.mode == SourceMode::Album {
                remaining -= size;
            }
        }
        true
    }
}

// Both the budget and the loader count the same recordings, in queue order.
fn distinct(ids: &[usize]) -> impl Iterator<Item = usize> + '_ {
    let mut seen = [false; MAX_TRACKS];
    ids.iter()
        .copied()
        .filter(move |&id| !std::mem::replace(&mut seen[id], true))
}

struct Reading {
    file: File,
    data: Vec<u8>,
    size: usize,
}

// All locks belong to the same album and are released together. Keep the
// allocation alive until munlock, including cancellation and error paths.
struct Locked(Arc<Vec<u8>>);

impl Locked {
    fn new(data: Arc<Vec<u8>>) -> io::Result<Self> {
        // SAFETY: the immutable Vec owns this complete, initialized range.
        if unsafe { libc::mlock(data.as_ptr().cast(), data.len()) } != 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(Self(data))
    }
}

impl Drop for Locked {
    fn drop(&mut self) {
        // SAFETY: the Arc still holds the exact allocation locked above.
        unsafe {
            libc::munlock(self.0.as_ptr().cast(), self.0.len());
        }
    }
}

#[derive(Default)]
pub(super) struct Cache {
    locks: Vec<Locked>,
    ready: HashMap<usize, Arc<Vec<u8>>>,
    pending: std::vec::IntoIter<usize>,
    reading: Option<Reading>,
    pub bytes: usize,
}

impl Cache {
    pub fn loading(&self) -> bool {
        self.pending.len() != 0
    }

    pub fn get(&self, id: usize) -> Option<Arc<Vec<u8>>> {
        self.ready.get(&id).cloned()
    }

    pub fn begin(&mut self, ids: &[usize]) {
        *self = Self::default();
        self.pending = distinct(ids).collect::<Vec<_>>().into_iter();
    }

    // Return to the command loop after each chunk. Do not open the sink until
    // every requested PCM payload is present and the source files are closed.
    pub fn step(&mut self, library: &[Recording], settings: Settings) -> io::Result<()> {
        let id = self.pending.as_slice()[0];
        if self.reading.is_none() {
            let record = &library[id];
            let file = record.open(0)?;
            let size = usize::try_from(record.wave.pcm_bytes()).map_err(io::Error::other)?;
            if size > settings.limit - self.bytes {
                return Err(io::Error::other("PCM memory limit exceeded"));
            }
            let mut data = Vec::new();
            data.try_reserve_exact(size).map_err(io::Error::other)?;
            self.reading = Some(Reading { file, data, size });
        }
        let reading = self.reading.as_mut().unwrap();
        let start = reading.data.len();
        let end = (start + 256 * 1024).min(reading.size);
        reading.data.resize(end, 0);
        reading.file.read_exact(&mut reading.data[start..end])?;
        self.bytes += end - start;
        if end == reading.size {
            let completed = self.reading.take().unwrap();
            let data = Arc::new(completed.data);
            if settings.lock_pcm {
                self.locks.push(Locked::new(data.clone())?);
            }
            self.ready.insert(id, data);
            self.pending.next();
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn source_defaults_and_capacity_are_checked() {
        let settings = Settings::parse(None, None, None).unwrap();
        assert_eq!(settings.mode, SourceMode::Streaming);
        assert_eq!(settings.limit, 1024 * 1024 * 1024);
        assert!(!settings.gapless);
        for (raw, expected) in [("0", false), ("1", true)] {
            let parsed = Settings::parse(None, None, Some(raw.as_ref())).unwrap();
            assert_eq!(parsed.gapless, expected);
        }
        assert!(Settings::parse(None, None, Some("2".as_ref())).is_err());
        for (mode, expected) in [
            ("streaming", SourceMode::Streaming),
            ("track", SourceMode::Track),
            ("album", SourceMode::Album),
        ] {
            let settings = Settings::parse(Some(mode.as_ref()), Some("2".as_ref()), None).unwrap();
            assert_eq!(settings.mode, expected);
            assert_eq!(settings.limit, 2 * 1024 * 1024);
        }
        for raw in ["", "zero", "0", "-1", "18446744073709551615"] {
            assert!(Settings::parse(None, Some(raw.as_ref()), None).is_err());
            assert!(Settings::parse(Some(raw.as_ref()), None, None).is_err());
        }
    }
}
