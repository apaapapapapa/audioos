//! Local, silent transport prototype. The UI and the music catalogue live elsewhere.
use std::convert::Infallible;
use std::time::{Duration, Instant};

use audioos_player::{Player, Track};
use axum::{
    Json, Router,
    extract::{DefaultBodyLimit, State},
    http::{StatusCode, header},
    response::{IntoResponse, Sse, sse::Event},
    routing::{get, post, put},
};
use futures_util::stream;
use serde::{Deserialize, Serialize};
use tokio::{net::TcpListener, sync::watch};

type Control = watch::Sender<Player>;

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
enum Command {
    Play,
    Pause,
    Stop,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Status {
    track_id: Option<u32>,
    elapsed_ms: u64,
    duration_ms: u64,
    playing: bool,
}

fn snapshot(player: &Player) -> Status {
    let p = player.position(Instant::now());
    Status {
        track_id: p.as_ref().map(|t| t.id),
        elapsed_ms: p.as_ref().map_or(0, |t| t.elapsed.as_millis() as u64),
        duration_ms: p.as_ref().map_or(0, |t| t.length.as_millis() as u64),
        playing: p.is_some_and(|t| t.playing),
    }
}

async fn status(State(control): State<Control>) -> impl IntoResponse {
    (
        [(header::CACHE_CONTROL, "no-store")],
        Json(snapshot(&control.borrow())),
    )
}

async fn queue(
    State(control): State<Control>,
    Json(input): Json<Queue>,
) -> Result<Json<Status>, StatusCode> {
    if input.tracks.len() > 256
        || input
            .tracks
            .iter()
            .any(|t| !(1..=86_400_000).contains(&t.duration_ms))
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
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
    control.send_replace(next);
    Ok(Json(snapshot(&control.borrow())))
}

async fn command(State(control): State<Control>, Json(cmd): Json<Command>) -> Json<Status> {
    control.send_modify(|p| match cmd {
        Command::Play => p.play(Instant::now()),
        Command::Pause => p.pause(Instant::now()),
        Command::Stop => p.stop(),
    });
    Json(snapshot(&control.borrow()))
}

async fn events(State(control): State<Control>) -> impl IntoResponse {
    // One snapshot on connect. Subsequent events wait for a command or a track boundary.
    let mut receiver = control.subscribe();
    receiver.mark_changed();
    let updates = stream::unfold((receiver, None), |(mut rx, deadline)| async move {
        if let Some(at) = deadline {
            tokio::select! {
                change = rx.changed() => change.ok()?,
                _ = tokio::time::sleep_until(at) => (),
            }
        } else {
            rx.changed().await.ok()?;
        }

        let state = snapshot(&rx.borrow_and_update());
        let next = state.playing.then(|| {
            tokio::time::Instant::now()
                + Duration::from_millis(state.duration_ms - state.elapsed_ms)
        });
        let event = Event::default()
            .json_data(state)
            .expect("scalar fields only");
        Some((Ok::<_, Infallible>(event), (rx, next)))
    });
    Sse::new(updates)
}

fn app() -> Router {
    Router::new()
        .route("/api/status", get(status))
        .route("/api/events", get(events))
        .route("/api/queue", put(queue))
        .route("/api/command", post(command))
        .layer(DefaultBodyLimit::max(32 * 1024))
        .with_state(watch::Sender::new(Player::default()))
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> std::io::Result<()> {
    let socket = TcpListener::bind("127.0.0.1:8787").await?;
    println!(
        "AudioOS • silent simulator on http://{}",
        socket.local_addr()?
    );
    axum::serve(socket, app()).await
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
        let app = app();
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
        let app = app();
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
