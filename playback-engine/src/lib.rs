//! Silent transport clock for exercising the controller without a DAC.
//! No network, runtime, file access or audio driver dependencies.

use std::time::{Duration, Instant};

pub struct Track {
    pub id: u32,
    pub length: Duration,
}

#[derive(Debug, PartialEq)]
pub struct Position {
    pub id: u32,
    pub elapsed: Duration,
    pub length: Duration,
    pub playing: bool,
}

#[derive(Default)]
pub struct Player {
    queue: Vec<Track>,
    offset: Duration,
    started: Option<Instant>,
}

impl Player {
    pub fn start(queue: Vec<Track>, index: usize, now: Instant) -> Option<Self> {
        if index >= queue.len() || queue.iter().any(|t| t.length.is_zero()) {
            return None;
        }
        Some(Self {
            offset: queue[..index].iter().map(|t| t.length).sum(),
            queue,
            started: Some(now),
        })
    }

    fn offset_at(&self, now: Instant) -> Duration {
        self.offset
            + self
                .started
                .map_or(Duration::ZERO, |t| now.duration_since(t))
    }

    // Resolve track boundaries on demand, even after all controllers disconnect.
    pub fn position(&self, now: Instant) -> Option<Position> {
        let mut elapsed = self.offset_at(now);
        for track in &self.queue {
            if elapsed < track.length {
                return Some(Position {
                    id: track.id,
                    elapsed,
                    length: track.length,
                    playing: self.started.is_some(),
                });
            }
            elapsed -= track.length;
        }
        self.queue.last().map(|track| Position {
            id: track.id,
            elapsed: track.length,
            length: track.length,
            playing: false,
        })
    }

    pub fn pause(&mut self, now: Instant) {
        self.offset = self.offset_at(now);
        self.started = None;
    }

    pub fn play(&mut self, now: Instant) {
        if self.offset_at(now) >= self.queue.iter().map(|t| t.length).sum() {
            self.stop();
        }
        if !self.queue.is_empty() {
            self.started.get_or_insert(now);
        }
    }

    pub fn stop(&mut self) {
        self.offset = Duration::ZERO;
        self.started = None;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn queue() -> Vec<Track> {
        [41, 42, 43]
            .map(|id| Track {
                id,
                length: Duration::from_secs(5),
            })
            .into()
    }

    #[test]
    fn advances_without_polling_and_restarts_after_end() {
        let t = Instant::now();
        let mut player = Player::start(queue(), 0, t).unwrap();
        let p = player.position(t + Duration::from_secs(10)).unwrap();
        assert_eq!((p.id, p.elapsed, p.playing), (43, Duration::ZERO, true));
        let end = t + Duration::from_secs(20);
        assert!(!player.position(end).unwrap().playing);
        player.play(end);
        assert_eq!(player.position(end).unwrap().id, 41);
    }

    #[test]
    fn pause_preserves_position_and_stop_rewinds() {
        let t = Instant::now();
        let mut player = Player::start(queue(), 1, t).unwrap();
        player.pause(t + Duration::from_secs(2));
        let later = t + Duration::from_secs(60);
        let p = player.position(later).unwrap();
        assert_eq!(
            (p.id, p.elapsed, p.playing),
            (42, Duration::from_secs(2), false)
        );
        player.play(later);
        assert_eq!(
            player.position(later + Duration::from_secs(3)).unwrap().id,
            43
        );
        player.stop();
        assert_eq!(player.position(later).unwrap().id, 41);
    }

    #[test]
    fn rejects_unplayable_queues() {
        let t = Instant::now();
        assert!(Player::start(vec![], 0, t).is_none());
        assert!(Player::start(queue(), 3, t).is_none());
        let mut tracks = queue();
        tracks[0].length = Duration::ZERO;
        assert!(Player::start(tracks, 0, t).is_none());
    }
}
