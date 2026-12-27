//! Entry point for the Host OS user-space service.
mod api;
mod probe;

use std::{env, io};
use tokio::net::TcpListener;

#[tokio::main(flavor = "current_thread")]
async fn main() -> io::Result<()> {
    let mut args = env::args_os().skip(1);
    match (args.next(), args.next()) {
        (None, None) => {}
        (Some(flag), None) if flag == "--probe-target" => return probe::run(),
        _ => return Err(io::Error::other("Usage: audioos-host [--probe-target]")),
    }

    let socket = TcpListener::bind("127.0.0.1:8787").await?;
    println!(
        "AudioOS Host • silent simulator on http://{}",
        socket.local_addr()?
    );
    axum::serve(socket, api::app()).await
}
