//! One blocking playback thread owns the file and sink. No per-block HTTP or UI updates.
use crate::api::{Command, Now, Status};
use audioos_audio_output::{Format, Output, Route};
use audioos_playback_engine::wav::Wave;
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
}

type Request = (Action, oneshot::Sender<Status>);

#[derive(Clone)]
pub struct Playback {
    pub library: Arc<[Recording]>,
    tx: mpsc::SyncSender<Request>,
}

impl Playback {
    pub fn start(
        route: Route,
        paths: Vec<PathBuf>,
        updates: watch::Sender<Now>,
    ) -> io::Result<Self> {
        if !(1..=256).contains(&paths.len()) {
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
        let worker = Worker {
            library: library.clone(),
            route,
            updates,
            queue: Vec::new(),
            index: 0,
            frame: 0,
            stream: None,
        };
        std::thread::Builder::new()
            .name("playback".into())
            .spawn(move || worker.run(rx))?;
        Ok(Self { library, tx })
    }

    pub async fn request(&self, action: Action) -> Option<Status> {
        let (tx, rx) = oneshot::channel();
        self.tx.try_send((action, tx)).ok()?;
        rx.await.ok()
    }
}

struct Stream {
    file: File,
    output: Box<dyn Output>,
    format: Format,
    block: Vec<u8>,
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
}

impl Worker {
    fn run(mut self, rx: mpsc::Receiver<Request>) {
        loop {
            let request = if self.stream.is_some() {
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
                let result = self.apply(action);
                let _ = reply.send(self.publish(result.err()));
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

    fn current(&self) -> Option<&Recording> {
        self.queue.get(self.index).map(|i| &self.library[*i])
    }

    fn open(&mut self) -> io::Result<()> {
        let Some(record) = self.current() else {
            return Ok(());
        };
        let wave = record.wave;
        let mut file = File::open(&record.path)?;
        if Wave::read(&mut file)? != wave {
            return Err(io::Error::other(
                "WAV changed. Restart the Host to reload its playlist",
            ));
        }
        wave.seek_frame(&mut file, self.frame)?;
        let format = Format {
            bits: wave.bits,
            rate: wave.rate,
        };
        self.stream = Some(Stream {
            file,
            output: self.route.open(format)?,
            format,
            block: vec![0; format.frame_bytes() * format.block_frames()],
            submitted: self.frame,
            position_ms: Arc::new(AtomicU64::new(self.frame * 1000 / u64::from(format.rate))),
        });
        Ok(())
    }

    fn apply(&mut self, action: Action) -> io::Result<()> {
        match action {
            Action::Replace(queue, index) => {
                self.stream = None;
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
                self.open()?;
            }
            Action::Control(Command::Pause) => {
                // Drain accepted frames before closing. Resume at exactly the next frame.
                self.finish_stream()?;
            }
            Action::Control(Command::Stop) => {
                self.stream = None;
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

    // Return true only at track boundaries. Device backpressure controls playback speed.
    fn pump(&mut self) -> io::Result<bool> {
        let total = self.current().unwrap().wave.frames;
        let stream = self.stream.as_mut().unwrap();
        let frames = (total - stream.submitted).min(stream.format.block_frames() as u64);
        let bytes = &mut stream.block[..frames as usize * stream.format.frame_bytes()];
        stream.file.read_exact(bytes)?;
        stream.output.write_frames(bytes)?;
        stream.submitted += frames;
        self.frame = stream.update_position();
        if stream.submitted < total {
            return Ok(false);
        }
        self.finish_stream()?;
        if self.index + 1 < self.queue.len() {
            self.index += 1;
            self.frame = 0;
            self.open()?;
        }
        Ok(true)
    }

    fn publish(&mut self, error: Option<io::Error>) -> Status {
        if let Some(ref error) = error {
            self.stream = None;
            eprintln!("Playback stopped: {error}");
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
            failed: error.is_some(),
            mode: self.updates.borrow().snapshot().mode,
        };
        let position = self.stream.as_ref().map(|s| Arc::clone(&s.position_ms));
        self.updates.send_replace(Now::Live(status, position));
        status
    }
}
