//! One blocking playback thread owns the file and sink. No per-block HTTP or UI updates.
mod affinity;
mod hints;
mod memory;
mod pure;
use crate::api::{Command, Now, Status};
use audioos_audio_output::{Format, Output, Route};
use audioos_playback_engine::wav::Wave;
use memory::Cache;
pub use memory::{Settings, SourceMode};
use pure::Pure;
use serde::Serialize;
use std::{
    fs::File,
    io::{self, Read},
    path::PathBuf,
    sync::{
        Arc,
        atomic::{AtomicU64, Ordering},
        mpsc,
    },
};
use tokio::sync::{oneshot, watch};

pub const MAX_TRACKS: usize = 256;

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Recording {
    id: u32,
    title: String,
    duration_ms: u64,
    #[serde(skip)]
    path: PathBuf,
    #[serde(skip)]
    wave: Wave,
}

impl Recording {
    fn open(&self, frame: u64) -> io::Result<File> {
        let mut file = File::open(&self.path)?;
        if Wave::read(&mut file)? != self.wave {
            return Err(io::Error::other(
                "WAV changed. Restart the Host to reload its playlist",
            ));
        }
        self.wave.seek_frame(&mut file, frame)?;
        Ok(file)
    }

    fn load((index, path): (usize, PathBuf)) -> io::Result<Self> {
        let wave = Wave::read(&mut File::open(&path)?)
            .map_err(|e| io::Error::other(format!("{}: {e}", path.display())))?;
        Ok(Self {
            id: index as u32 + 1,
            title: path
                .file_stem()
                .unwrap_or_default()
                .to_string_lossy()
                .into_owned(),
            duration_ms: wave.duration_ms(),
            path,
            wave,
        })
    }
}

pub enum Action {
    Replace(Vec<usize>, usize),
    Control(Command),
    Select(SourceMode),
    Pure(bool),
}

pub enum Rejected {
    Busy,
    Capacity,
    Unavailable,
}

type Request = (Action, oneshot::Sender<Result<Status, Rejected>>);

#[derive(Clone)]
pub struct Playback {
    pub library: Arc<[Recording]>,
    pub report: watch::Receiver<Option<Arc<pure::Report>>>,
    tx: mpsc::SyncSender<Request>,
}

impl Playback {
    pub fn start(
        route: Route,
        paths: Vec<PathBuf>,
        settings: Settings,
        updates: watch::Sender<Now>,
    ) -> io::Result<Self> {
        if !(1..=MAX_TRACKS).contains(&paths.len()) {
            return Err(io::Error::other(
                "provide 1–256 WAV files, set AUDIOOS_PLAYLIST or use --demo",
            ));
        }
        let library: Arc<[Recording]> = paths
            .into_iter()
            .enumerate()
            .map(Recording::load)
            .collect::<io::Result<_>>()?;
        let (tx, rx) = mpsc::sync_channel(8);
        let pure = Pure::default();
        let report = pure.last.subscribe();
        let worker = Worker {
            pure,
            library: library.clone(),
            route,
            updates,
            queue: Vec::new(),
            index: 0,
            frame: 0,
            stream: None,
            settings,
            cache: Cache::default(),
            paused: false,
        };
        let cpu = std::env::var_os("AUDIOOS_WORKER_CPU");
        let (ready, startup) = mpsc::sync_channel(1);
        std::thread::Builder::new()
            .name("playback".into())
            .spawn(move || {
                let result = affinity::configure(cpu.as_deref());
                let configured = result.is_ok();
                if ready.send(result).is_ok() && configured {
                    worker.run(rx);
                }
            })?;
        // Fail before binding HTTP or opening a sink if the worker cannot pin.
        startup.recv().map_err(io::Error::other)??;
        Ok(Self {
            library,
            report,
            tx,
        })
    }

    pub async fn request(&self, action: Action) -> Result<Status, Rejected> {
        let (tx, rx) = oneshot::channel();
        self.tx
            .try_send((action, tx))
            .map_err(|_| Rejected::Unavailable)?;
        rx.await.unwrap_or(Err(Rejected::Unavailable))
    }
}

enum Input {
    File(File, Vec<u8>),
    Memory(Arc<Vec<u8>>),
}

struct Stream {
    input: Input,
    output: Box<dyn Output>,
    format: Format,
    // The source cursor can lead Worker::frame by one unconfirmed block.
    submitted: u64,
    // Only the playback thread writes this. A new stream gets its own counter so
    // replacing a track can never move a pending snapshot of the previous one.
    position_ms: Arc<AtomicU64>,
}

impl Stream {
    fn update_position(&self) -> u64 {
        let frame = self.submitted - self.output.pending_frames() as u64;
        self.position_ms.store(
            frame * 1000 / u64::from(self.format.rate),
            Ordering::Relaxed,
        );
        frame
    }
}

struct Worker {
    library: Arc<[Recording]>,
    route: Route,
    updates: watch::Sender<Now>,
    queue: Vec<usize>,
    index: usize,
    frame: u64,
    stream: Option<Stream>,
    settings: Settings,
    cache: Cache,
    pure: Pure,
    paused: bool,
}

impl Worker {
    fn run(mut self, rx: mpsc::Receiver<Request>) {
        loop {
            let request = if self.stream.is_some() || self.cache.loading() {
                match rx.try_recv() {
                    Ok(request) => Some(request),
                    Err(mpsc::TryRecvError::Disconnected) => break,
                    Err(mpsc::TryRecvError::Empty) => None,
                }
            } else {
                let Ok(request) = rx.recv() else { break };
                Some(request)
            };
            if let Some((action, reply)) = request {
                if reply.is_closed() {
                    continue;
                }
                let result = self.validate(&action).map(|()| {
                    let error = self.apply(action).err();
                    self.publish(error)
                });
                let _ = reply.send(result);
            } else {
                match self.pump() {
                    Ok(false) => {}
                    Ok(true) => {
                        self.publish(None);
                    }
                    Err(error) => {
                        self.publish(Some(error));
                    }
                }
            }
        }
    }

    fn validate(&self, action: &Action) -> Result<(), Rejected> {
        let queue = match action {
            Action::Select(_) | Action::Pure(_)
                if self.stream.is_some() || self.cache.loading() || self.paused =>
            {
                return Err(Rejected::Busy);
            }
            Action::Select(mode) if *mode != SourceMode::Album && self.settings.album_only() => {
                return Err(Rejected::Busy);
            }
            Action::Pure(_)
                if self.settings.mode != SourceMode::Album
                    || self.settings.prefetch
                    || matches!(self.route, Route::Remote(_)) =>
            {
                return Err(Rejected::Busy);
            }
            Action::Control(Command::Pause | Command::Play) if self.cache.loading() => {
                return Err(Rejected::Busy);
            }
            Action::Control(Command::Play) if self.stream.is_none() => &self.queue,
            Action::Replace(queue, _) => queue,
            _ => return Ok(()),
        };
        if self.settings.fits(queue, &self.library) {
            Ok(())
        } else {
            Err(Rejected::Capacity)
        }
    }

    fn current(&self) -> Option<&Recording> {
        self.queue.get(self.index).map(|i| &self.library[*i])
    }

    fn open(&mut self) -> io::Result<()> {
        self.paused = false;
        let Some(record) = self.current() else {
            return Ok(());
        };
        let wave = record.wave;
        let format = Format {
            bits: wave.bits,
            rate: wave.rate,
        };
        let id = self.queue[self.index];
        let input = if self.settings.mode == SourceMode::Streaming {
            Input::File(
                record.open(self.frame)?,
                vec![0; format.frame_bytes() * format.block_frames()],
            )
        } else if let Some(data) = self.cache.get(id) {
            Input::Memory(data)
        } else {
            self.cache
                .begin(if self.settings.mode == SourceMode::Album {
                    &self.queue
                } else {
                    std::slice::from_ref(&id)
                });
            return Ok(());
        };
        let position_ms = self
            .pure
            .position(self.frame * 1000 / u64::from(format.rate));
        self.stream = Some(Stream {
            input,
            output: self.route.open(format)?,
            format,
            submitted: self.frame,
            position_ms,
        });
        Ok(())
    }

    fn finish_report(&mut self, outcome: &'static str) {
        let id = self.current().map(|r| r.id);
        self.pure.finish(outcome, id, self.frame);
    }

    fn apply(&mut self, action: Action) -> io::Result<()> {
        match action {
            Action::Pure(enabled) => self.settings.pure = enabled,
            Action::Select(mode) => {
                self.settings.mode = mode;
            }
            Action::Replace(queue, index) => {
                self.stream = None;
                self.finish_report("replaced");
                if self.settings.pure {
                    self.pure.begin(queue.len() - index);
                }
                // Skipping within the same loaded album must work with the NAS disconnected.
                if self.settings.mode != SourceMode::Album
                    || self.queue != queue
                    || self.cache.loading()
                {
                    self.cache = Cache::default();
                }
                self.queue = queue;
                self.index = index;
                self.frame = 0;
                self.open()?;
            }
            Action::Control(Command::Play) if self.stream.is_none() => {
                if self.current().is_some_and(|t| self.frame == t.wave.frames) {
                    self.index = 0;
                    self.frame = 0;
                }
                if self.settings.pure && !self.paused && self.current().is_some() {
                    self.pure.begin(self.queue.len() - self.index);
                }
                self.open()?;
            }
            Action::Control(Command::Pause) if self.stream.is_some() => {
                // Drain accepted frames before closing. Resume at exactly the next frame.
                self.finish_stream()?;
                self.paused = true;
                self.pure.paused();
            }
            Action::Control(Command::Stop) => {
                self.stream = None;
                self.finish_report("stopped");
                self.cache = Cache::default();
                self.paused = false;
                self.index = 0;
                self.frame = 0;
            }
            _ => {}
        }
        Ok(())
    }

    fn finish_stream(&mut self) -> io::Result<()> {
        if let Some(mut stream) = self.stream.take() {
            let result = stream.output.finish();
            // A failed device drain can still follow a successful final PCM ACK.
            self.frame = stream.update_position();
            result?;
        }
        Ok(())
    }

    // Only join preloaded tracks on natural advance. A paused or replaced
    // queue still closes the sink, as does any format change.
    fn join_next(&mut self) -> io::Result<bool> {
        if !self.settings.gapless || self.settings.mode != SourceMode::Album {
            return Ok(false);
        }
        let Some(&id) = self.queue.get(self.index + 1) else {
            return Ok(false);
        };
        let wave = self.library[id].wave;
        let stream = self.stream.as_mut().unwrap();
        if stream.format.rate != wave.rate || stream.format.bits != wave.bits {
            return Ok(false);
        }
        let data = self
            .cache
            .get(id)
            .ok_or_else(|| io::Error::other("missing preloaded track"))?;
        // Never publish the next ID until the Target has accepted the last
        // block of the current track. Keep the device queue playing.
        stream.output.confirm_pending()?;
        stream.update_position();
        stream.input = Input::Memory(data);
        stream.submitted = 0;
        stream.position_ms = self.pure.position(0);
        self.index += 1;
        self.frame = 0;
        Ok(true)
    }

    // Publish at preload completion and track boundaries. Device backpressure controls playback speed.
    fn pump(&mut self) -> io::Result<bool> {
        if self.cache.loading() {
            self.cache.step(&self.library, self.settings)?;
            if self.cache.loading() {
                return Ok(false);
            }
            self.open()?;
            return Ok(true);
        }
        let total = self.current().unwrap().wave.frames;
        let stream = self.stream.as_mut().unwrap();
        let frames = (total - stream.submitted).min(stream.format.block_frames() as u64);
        let width = stream.format.frame_bytes();
        let len = frames as usize * width;
        let bytes = match &mut stream.input {
            Input::File(file, block) => {
                file.read_exact(&mut block[..len])?;
                &block[..len]
            }
            Input::Memory(data) => {
                let start = stream.submitted as usize * width;
                if self.settings.prefetch {
                    let block = stream.format.block_frames() * width;
                    hints::next(data, start + len, block);
                }
                &data[start..start + len]
            }
        };
        stream.output.write_frames(bytes)?;
        stream.submitted += frames;
        self.pure.submitted(frames);
        self.frame = stream.update_position();
        if stream.submitted < total {
            return Ok(false);
        }
        if self.join_next()? {
            return Ok(true);
        }
        self.finish_stream()?;
        if self.index + 1 < self.queue.len() {
            self.index += 1;
            self.frame = 0;
            self.open()?;
        } else {
            self.cache = Cache::default();
        }
        Ok(true)
    }

    fn publish(&mut self, error: Option<io::Error>) -> Status {
        if let Some(ref error) = error {
            self.stream = None;
            self.cache = Cache::default();
            self.paused = false;
            self.finish_report("failed");
            eprintln!("Playback stopped: {error}");
        } else if self.stream.is_none() && !self.cache.loading() && !self.paused {
            self.finish_report("complete");
        }
        let record = self.current();
        let status = Status {
            track_id: record.map(|r| r.id),
            duration_ms: record.map_or(0, |r| r.duration_ms),
            elapsed_ms: record.map_or(0, |r| {
                if self.frame == r.wave.frames {
                    r.duration_ms
                } else {
                    self.frame * 1000 / u64::from(r.wave.rate)
                }
            }),
            playing: self.stream.is_some(),
            source_mode: self.settings.mode,
            pure_playback: self.settings.pure,
            prefetch: self.settings.prefetch,
            lock_pcm: self.settings.lock_pcm,
            loading: self.cache.loading(),
            paused: self.paused,
            memory_bytes: self.cache.bytes,
            memory_limit_bytes: self.settings.limit,
            failed: error.is_some(),
            mode: self.updates.borrow().snapshot().mode,
        };
        if status.loading {
            self.pure.event("loading", status.track_id, self.frame);
        } else if status.playing {
            self.pure.event("playing", status.track_id, self.frame);
        } else if status.paused {
            self.pure.event("paused", status.track_id, self.frame);
        }
        let position = self.stream.as_ref().map(|s| Arc::clone(&s.position_ms));
        self.updates.send_replace(Now::Live(status, position));
        status
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    #[test]
    fn cancel_mid_load_discards_partial_pcm_and_never_opens_a_sink() {
        let path = std::env::temp_dir().join(format!("audioos-v6-{}.wav", std::process::id()));
        let mut file = File::create_new(&path).unwrap();
        let bytes = 512 * 1024u32;
        file.write_all(b"RIFF").unwrap();
        file.write_all(&(bytes + 36).to_le_bytes()).unwrap();
        file.write_all(b"WAVEfmt \x10\0\0\0\x01\0\x02\0\x80\xbb\0\0\0\xee\x02\0\x04\0\x10\0data")
            .unwrap();
        file.write_all(&bytes.to_le_bytes()).unwrap();
        file.set_len(u64::from(bytes) + 44).unwrap();
        drop(file);
        let record = Recording::load((0, path.clone())).unwrap();
        let mut worker = Worker {
            library: Arc::from([record]),
            route: Route::Remote("127.0.0.1:0".parse().unwrap()),
            updates: watch::Sender::new(Now::Live(Status::default(), None)),
            queue: Vec::new(),
            index: 0,
            frame: 0,
            stream: None,
            settings: Settings {
                mode: SourceMode::Track,
                limit: bytes as usize,
                gapless: false,
                pure: false,
                prefetch: false,
                lock_pcm: false,
            },
            pure: Pure::default(),
            cache: Cache::default(),
            paused: false,
        };
        worker.apply(Action::Replace(vec![0], 0)).unwrap();
        assert!(matches!(
            worker.validate(&Action::Select(SourceMode::Streaming)),
            Err(Rejected::Busy)
        ));
        assert!(!worker.pump().unwrap());
        assert!(worker.cache.loading() && worker.stream.is_none());
        assert_eq!(worker.cache.bytes, 256 * 1024);
        worker.apply(Action::Control(Command::Stop)).unwrap();
        let stopped = worker.publish(None);
        assert!(!stopped.loading && !stopped.playing && !stopped.failed);
        assert_eq!(stopped.memory_bytes, 0);
        assert!(worker.cache.get(0).is_none());

        // Cancel after the first track has been cached and a second read is in flight.
        let second = Recording::load((1, path.clone())).unwrap();
        let first = Recording::load((0, path.clone())).unwrap();
        worker.library = Arc::from([first, second]);
        worker.settings.mode = SourceMode::Album;
        worker.settings.limit *= 2;
        worker.apply(Action::Replace(vec![0, 1], 0)).unwrap();
        for _ in 0..3 {
            assert!(!worker.pump().unwrap());
        }
        std::fs::remove_file(path).unwrap();
        let ready = Arc::downgrade(&worker.cache.get(0).unwrap());
        assert_eq!(worker.cache.bytes, 768 * 1024);
        assert!(worker.cache.loading() && worker.stream.is_none());
        worker.apply(Action::Control(Command::Stop)).unwrap();
        assert_eq!(worker.publish(None).memory_bytes, 0);
        assert!(ready.upgrade().is_none() && !worker.cache.loading());
    }
}
