//! In-guest client only. systemd must have started the packaged service independently.
use audioos_audio_output::{Format, Route};
use serde_json::{Value, json};
use std::fs;
use std::io::{self, Read, Write};
use std::net::TcpStream;
use std::thread::sleep;
use std::time::{Duration, Instant};

const LIMIT: Duration = Duration::from_secs(10);
const FRAMES: usize = 32_771;

fn wait<T>(mut check: impl FnMut() -> io::Result<Option<T>>) -> io::Result<T> {
    let start = Instant::now();
    loop {
        match check() {
            Ok(Some(value)) => return Ok(value),
            Ok(None) => (),
            Err(e) if e.kind() == io::ErrorKind::ConnectionRefused => (),
            Err(e) => return Err(e),
        }
        if start.elapsed() >= LIMIT {
            return Err(io::Error::new(io::ErrorKind::TimedOut, "guest readiness"));
        }
        sleep(Duration::from_millis(20));
    }
}

fn api(request: &str, body: &str) -> io::Result<Value> {
    let mut conn = TcpStream::connect("127.0.0.1:8787")?;
    conn.set_read_timeout(Some(LIMIT))?;
    conn.set_write_timeout(Some(LIMIT))?;
    write!(
        conn,
        "{request} HTTP/1.0\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    )?;
    let mut response = String::new();
    conn.take(8192).read_to_string(&mut response)?;
    let (head, content) = response.split_once("\r\n\r\n").expect("HTTP response");
    assert_eq!(head.split_whitespace().nth(1), Some("200"), "{response}");
    Ok(serde_json::from_str(content)?)
}

fn host(id: usize, format: Format) -> io::Result<()> {
    let body = json!({"index":0, "tracks":[{"id":id,"durationMs":1}]}).to_string();
    let queued = api("PUT /api/queue", &body)?;
    assert_eq!(queued["trackId"], id);
    assert_eq!(queued["playing"], true);
    wait(|| {
        let state = api("GET /api/status", "")?;
        assert_eq!(state["mode"], "standalone");
        assert_eq!(state["trackId"], id);
        assert_eq!(state["failed"], false);
        if state["playing"] == false {
            let ms = (FRAMES * 1000).div_ceil(format.rate as usize);
            assert_eq!(state["elapsedMs"], ms);
            return Ok(Some(()));
        }
        Ok(None)
    })
}

fn target(data: &[u8], format: Format) -> io::Result<()> {
    let route = Route::Remote("127.0.0.1:8788".parse().unwrap());
    let mut output = wait(|| route.open(format).map(Some))?;
    for block in data.chunks(format.block_frames() * format.frame_bytes()) {
        output.write_frames(block)?;
    }
    output.finish()
}

fn main() -> io::Result<()> {
    let version = fs::read_to_string("/etc/audioos/image-id")?;
    let (release, role) = version.trim().split_once(' ').expect("image identity");
    assert_eq!(fs::read_to_string("/proc/1/comm")?.trim(), "systemd");
    wait(|| {
        Ok(fs::read_to_string("/proc/asound/cards")?
            .contains("QEMU USB Audio")
            .then_some(()))
    })?;
    println!("V3_BOOT {release} {role} systemd USB-Audio");
    if role == "host" {
        wait(|| api("GET /api/status", "").map(Some))?;
    }
    let formats = [
        (44100, 16),
        (48000, 16),
        (96000, 24),
        (192000, 24),
        (192000, 32),
    ];
    for (i, (rate, bits)) in formats.into_iter().enumerate() {
        let format = Format { rate, bits };
        let encoding = match bits {
            16 => "S16_LE",
            24 => "S24_3LE",
            32 => "S32_LE",
            _ => unreachable!(),
        };
        let expected = fs::read(format!("/srv/audioos/{rate}-{bits}.pcm"))?;
        assert_eq!(expected.len(), FRAMES * format.frame_bytes());
        let path = format!("/run/audioos-v3/{rate}-{encoding}-2.raw");
        assert!(!fs::exists(&path)?, "stale capture");
        match role {
            "host" => host(i + 1, format)?,
            "target" => target(&expected, format)?,
            _ => panic!("unknown role"),
        }
        let actual = fs::read(path)?;
        assert!(
            actual == expected,
            "PCM mismatch at {rate}/{bits}, {} bytes",
            actual.len()
        );
        println!("V3_PCM {rate} {encoding} 2 {FRAMES} identical");
    }
    println!("V3_PASS {release} {role}");
    Ok(())
}
