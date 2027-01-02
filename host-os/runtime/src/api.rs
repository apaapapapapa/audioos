//! The Host owns the controller API. No web framework enters the engine or the Target.
use crate::playback::{Action, MAX_TRACKS, Playback, Recording, Rejected, Settings, SourceMode};
use audioos_audio_output::Route;
use std::time::{Duration, Instant};
use std::{
    convert::Infallible,
    io,
    path::PathBuf,
    sync::{
        Arc,
        atomic::{AtomicU64, Ordering},
    },
};

use audioos_playback_engine::{Player, Track};
use axum::{
    Json, Router,
    extract::{DefaultBodyLimit, State},
    http::{StatusCode, header},
    response::{IntoResponse, Sse, sse::Event},
    routing::{get, post, put},
};
use futures_util::stream;
use serde::{Deserialize, Serialize};
use tokio::sync::watch;

#[derive(Clone)]
struct Control {
    now: watch::Sender<Now>,
    live: Option<Playback>,
}

pub enum Now {
    Demo(Player),
    Live(Status, Option<Arc<AtomicU64>>),
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Item {
    id: u32,
    duration_ms: u32,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Queue {
    tracks: Vec<Item>,
    index: usize,
}

#[derive(Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Command {
    Play,
    Pause,
    Stop,
}

#[derive(Clone, Copy, Serialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct Status {
    pub mode: &'static str,
    pub track_id: Option<u32>,
    pub elapsed_ms: u64,
    pub duration_ms: u64,
    pub playing: bool,
    pub failed: bool,
    pub source_mode: SourceMode,
    pub pure_playback: bool,
    pub prefetch: bool,
    pub lock_pcm: bool,
    pub loading: bool,
    pub paused: bool,
    pub memory_bytes: usize,
    pub memory_limit_bytes: usize,
}

impl Now {
    pub fn snapshot(&self) -> Status {
        match self {
            Self::Demo(player) => {
                let p = player.position(Instant::now());
                Status {
                    mode: "demo",
                    track_id: p.as_ref().map(|t| t.id),
                    elapsed_ms: p.as_ref().map_or(0, |t| t.elapsed.as_millis() as u64),
                    duration_ms: p.as_ref().map_or(0, |t| t.length.as_millis() as u64),
                    playing: p.is_some_and(|t| t.playing),
                    ..Status::default()
                }
            }
            Self::Live(status, position) => {
                let mut state = *status;
                // A new controller must not count time spent waiting for reads or Target ACKs.
                if let Some(ms) = position {
                    state.elapsed_ms = ms.load(Ordering::Relaxed);
                }
                state
            }
        }
    }
}

type Reply = Result<(StatusCode, Json<Status>), StatusCode>;

async fn submit(live: &Playback, action: Action) -> Reply {
    let status = live.request(action).await.map_err(|err| match err {
        Rejected::Busy => StatusCode::CONFLICT,
        Rejected::Capacity => StatusCode::PAYLOAD_TOO_LARGE,
        Rejected::Unavailable => StatusCode::SERVICE_UNAVAILABLE,
    })?;
    if status.failed {
        return Err(StatusCode::BAD_GATEWAY);
    }
    let code = if status.loading {
        StatusCode::ACCEPTED
    } else {
        StatusCode::OK
    };
    Ok((code, Json(status)))
}

async fn source(State(control): State<Control>, Json(mode): Json<SourceMode>) -> Reply {
    let live = control.live.as_ref().ok_or(StatusCode::CONFLICT)?;
    submit(live, Action::Select(mode)).await
}

async fn pure(State(control): State<Control>, Json(enabled): Json<bool>) -> Reply {
    let live = control.live.as_ref().ok_or(StatusCode::CONFLICT)?;
    submit(live, Action::Pure(enabled)).await
}

async fn report(State(control): State<Control>) -> impl IntoResponse {
    // Release the watch borrow before serialization on the HTTP thread.
    let report = control.live.and_then(|live| live.report.borrow().clone());
    (
        [(header::CACHE_CONTROL, "no-store")],
        Json(report.as_deref()).into_response(),
    )
}

async fn status(State(control): State<Control>) -> impl IntoResponse {
    (
        [(header::CACHE_CONTROL, "no-store")],
        Json(control.now.borrow().snapshot()),
    )
}

async fn queue(State(control): State<Control>, Json(input): Json<Queue>) -> Reply {
    if input.index >= input.tracks.len()
        || input.tracks.len() > MAX_TRACKS
        || input
            .tracks
            .iter()
            .any(|t| !(1..=86_400_000).contains(&t.duration_ms))
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if let Some(live) = &control.live {
        // IDs are a local allowlist. Never open paths supplied by HTTP clients.
        let indices = input
            .tracks
            .iter()
            .map(|t| {
                let i = t.id.checked_sub(1)? as usize;
                live.library.get(i).map(|_| i)
            })
            .collect::<Option<Vec<_>>>()
            .ok_or(StatusCode::UNPROCESSABLE_ENTITY)?;
        return submit(live, Action::Replace(indices, input.index)).await;
    }
    let tracks = input
        .tracks
        .into_iter()
        .map(|t| Track {
            id: t.id,
            length: Duration::from_millis(t.duration_ms.into()),
        })
        .collect();
    let next = Player::start(tracks, input.index, Instant::now())
        .ok_or(StatusCode::UNPROCESSABLE_ENTITY)?;
    control.now.send_replace(Now::Demo(next));
    Ok((StatusCode::OK, Json(control.now.borrow().snapshot())))
}

async fn command(State(control): State<Control>, Json(cmd): Json<Command>) -> Reply {
    if let Some(live) = &control.live {
        return submit(live, Action::Control(cmd)).await;
    }
    control.now.send_modify(|state| {
        if let Now::Demo(p) = state {
            match cmd {
                Command::Play => p.play(Instant::now()),
                Command::Pause => p.pause(Instant::now()),
                Command::Stop => p.stop(),
            }
        }
    });
    Ok((StatusCode::OK, Json(control.now.borrow().snapshot())))
}

#[derive(Serialize)]
struct Update<'a> {
    #[serde(flatten)]
    status: Status,
    #[serde(skip_serializing_if = "Option::is_none")]
    tracks: Option<&'a [Recording]>,
}

async fn events(State(control): State<Control>) -> impl IntoResponse {
    // One snapshot on connect. Subsequent events wait for a command or a track boundary.
    let library = control.live.map(|live| live.library);
    let mut receiver = control.now.subscribe();
    receiver.mark_changed();
    let updates = stream::unfold(
        (receiver, None, library),
        |(mut rx, deadline, library)| async move {
            if let Some(at) = deadline {
                tokio::select! {
                    change = rx.changed() => change.ok()?,
                    _ = tokio::time::sleep_until(at) => (),
                }
            } else {
                rx.changed().await.ok()?;
            }

            let state = rx.borrow_and_update().snapshot();
            let next = (state.mode == "demo" && state.playing).then(|| {
                tokio::time::Instant::now()
                    + Duration::from_millis(state.duration_ms - state.elapsed_ms)
            });
            let event = Event::default()
                .json_data(Update {
                    status: state,
                    tracks: library.as_deref(),
                })
                .expect("scalar fields only");
            Some((Ok::<_, Infallible>(event), (rx, next, None)))
        },
    );
    Sse::new(updates)
}

pub fn live(
    mode: &'static str,
    route: Route,
    paths: Vec<PathBuf>,
    settings: Settings,
) -> io::Result<Router> {
    let now = watch::Sender::new(Now::Live(
        Status {
            mode,
            source_mode: settings.mode,
            pure_playback: settings.pure,
            prefetch: settings.prefetch,
            lock_pcm: settings.lock_pcm,
            memory_limit_bytes: settings.limit,
            ..Status::default()
        },
        None,
    ));
    let live = Some(Playback::start(route, paths, settings, now.clone())?);
    Ok(router(Control { now, live }))
}

pub fn demo() -> Router {
    router(Control {
        now: watch::Sender::new(Now::Demo(Player::default())),
        live: None,
    })
}

fn router(control: Control) -> Router {
    Router::new()
        .route("/api/status", get(status))
        .route("/api/events", get(events))
        .route("/api/queue", put(queue))
        .route("/api/source", put(source))
        .route("/api/pure", get(report).put(pure))
        .route("/api/command", post(command))
        .layer(DefaultBodyLimit::max(32 * 1024))
        .with_state(control)
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::{
        body::{Body, to_bytes},
        http::Request,
    };
    use tower::ServiceExt;

    async fn request(
        app: &Router,
        method: &str,
        path: &str,
        json: &'static str,
    ) -> (StatusCode, String) {
        let request = Request::builder()
            .method(method)
            .uri(path)
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(json))
            .unwrap();
        let response = app.clone().oneshot(request).await.unwrap();
        let status = response.status();
        let body = to_bytes(response.into_body(), 1024).await.unwrap();
        (status, String::from_utf8(body.to_vec()).unwrap())
    }

    #[tokio::test]
    async fn invalid_replacement_does_not_interrupt_current_track() {
        let app = demo();
        let queue = r#"{"tracks":[{"id":5,"durationMs":60000}],"index":0}"#;
        assert_eq!(
            request(&app, "PUT", "/api/queue", queue).await.0,
            StatusCode::OK
        );
        let invalid = r#"{"tracks":[],"index":0}"#;
        assert_eq!(
            request(&app, "PUT", "/api/queue", invalid).await.0,
            StatusCode::UNPROCESSABLE_ENTITY
        );
        let (_, body) = request(&app, "GET", "/api/status", "").await;
        assert!(body.contains(r#""trackId":5"#) && body.contains(r#""playing":true"#));
        let (_, body) = request(&app, "POST", "/api/command", r#""pause""#).await;
        assert!(body.contains(r#""playing":false"#));
    }

    #[tokio::test]
    async fn no_periodic_events_while_stopped() {
        use futures_util::StreamExt;
        let app = demo();
        let response = app
            .clone()
            .oneshot(Request::get("/api/events").body(Body::empty()).unwrap())
            .await
            .unwrap();
        let mut stream = response.into_body().into_data_stream();
        assert!(stream.next().await.unwrap().is_ok());
        assert!(
            tokio::time::timeout(Duration::from_millis(30), stream.next())
                .await
                .is_err()
        );
        request(
            &app,
            "PUT",
            "/api/queue",
            r#"{"tracks":[{"id":1,"durationMs":1000}],"index":0}"#,
        )
        .await;
        let event = tokio::time::timeout(Duration::from_secs(1), stream.next())
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        assert!(
            std::str::from_utf8(&event)
                .unwrap()
                .contains(r#""playing":true"#)
        );
    }
}
