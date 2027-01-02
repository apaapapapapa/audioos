//! Bounded, per-queue metadata. No logging thread, clocks, or file I/O in the render loop.
use super::{Arc, AtomicU64, Ordering, Serialize, watch};
use std::collections::VecDeque;

const EVENTS: usize = 512;

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Event {
    state: &'static str,
    track_id: Option<u32>,
    frame: u64,
}

#[derive(Serialize)]
pub struct Report {
    outcome: &'static str,
    frames: u64,
    dropped: u64,
    events: VecDeque<Event>,
}

struct Session {
    report: Report,
    positions: Vec<Arc<AtomicU64>>,
}

pub(super) struct Pure {
    active: Option<Session>,
    pub last: watch::Sender<Option<Arc<Report>>>,
}

impl Default for Pure {
    fn default() -> Self {
        Self {
            active: None,
            last: watch::Sender::new(None),
        }
    }
}

impl Pure {
    pub fn begin(&mut self, tracks: usize) {
        self.active = Some(Session {
            report: Report {
                outcome: "active",
                frames: 0,
                dropped: 0,
                events: VecDeque::with_capacity(EVENTS),
            },
            // Never reuse a counter that may still be visible to a controller.
            positions: (0..tracks).map(|_| Arc::new(AtomicU64::new(0))).collect(),
        });
    }

    pub fn position(&mut self, ms: u64) -> Arc<AtomicU64> {
        let Some(session) = self.active.as_mut() else {
            return Arc::new(AtomicU64::new(ms));
        };
        let counter = session.positions.pop().expect("reserved position");
        counter.store(ms, Ordering::Relaxed);
        counter
    }

    pub fn submitted(&mut self, frames: u64) {
        if let Some(session) = self.active.as_mut() {
            session.report.frames += frames;
        }
    }

    pub fn event(&mut self, state: &'static str, track_id: Option<u32>, frame: u64) {
        if let Some(session) = self.active.as_mut() {
            let report = &mut session.report;
            if report.events.len() == EVENTS {
                report.events.pop_front();
                report.dropped += 1;
            }
            report.events.push_back(Event {
                state,
                track_id,
                frame,
            });
        }
    }

    pub fn paused(&mut self) {
        if let Some(session) = self.active.as_mut() {
            // The output is closed. Reserve a fresh counter for resume.
            session.positions.push(Arc::new(AtomicU64::new(0)));
        }
    }

    pub fn finish(&mut self, outcome: &'static str, id: Option<u32>, frame: u64) {
        self.event(outcome, id, frame);
        if let Some(mut session) = self.active.take() {
            session.report.outcome = outcome;
            self.last.send_replace(Some(Arc::new(session.report)));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bounded_history_and_independent_positions() {
        let mut pure = Pure::default();
        pure.begin(2);
        let first = pure.position(0);
        pure.paused();
        let resumed = pure.position(17);
        let second = pure.position(0);
        second.store(32, Ordering::Relaxed);
        assert_eq!(first.load(Ordering::Relaxed), 0);
        assert_eq!(resumed.load(Ordering::Relaxed), 17);
        for i in 0..EVENTS {
            pure.event("playing", Some(1), i as u64);
        }
        pure.submitted(4);
        pure.finish("stopped", Some(2), 4);
        let snapshot = pure.last.borrow();
        let report = snapshot.as_ref().unwrap();
        assert_eq!(report.dropped, 1);
        assert_eq!(report.frames, 4);
        assert_eq!(report.events.len(), EVENTS);
        assert_eq!(report.events[0].frame, 1);
        assert_eq!(report.events[EVENTS - 1].state, "stopped");
    }
}
