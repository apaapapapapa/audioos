//! Optional Linux affinity for the calling playback thread only.
use std::{ffi::OsStr, io};

const INVALID: &str = "AUDIOOS_WORKER_CPU must name one allowed logical CPU";

pub(super) fn configure(value: Option<&OsStr>) -> io::Result<()> {
    let Some(raw) = value else {
        return Ok(());
    };
    let cpu = raw
        .to_str()
        .filter(|s| s.bytes().all(|b| b.is_ascii_digit()))
        .and_then(|s| s.parse::<usize>().ok())
        .ok_or_else(|| io::Error::other(INVALID))?;
    pin(cpu)
}

#[cfg(target_os = "linux")]
fn current() -> io::Result<libc::cpu_set_t> {
    // SAFETY: zero is a valid empty CPU mask. PID 0 means the calling thread.
    let mut mask = unsafe { std::mem::zeroed::<libc::cpu_set_t>() };
    let size = std::mem::size_of_val(&mask);
    // SAFETY: mask is writable for exactly size bytes.
    if unsafe { libc::sched_getaffinity(0, size, &mut mask) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(mask)
}

#[cfg(target_os = "linux")]
fn pin(cpu: usize) -> io::Result<()> {
    let mut mask = current()?;
    // SAFETY: check the fixed mask bound before using any indexed CPU_* helper.
    if cpu >= libc::CPU_SETSIZE as usize || !unsafe { libc::CPU_ISSET(cpu, &mask) } {
        return Err(io::Error::other(INVALID));
    }
    // SAFETY: mask is a valid cpu_set_t and cpu is in bounds. Only narrow the
    // inherited set, without changing the process leader or the scheduler.
    unsafe {
        libc::CPU_ZERO(&mut mask);
        libc::CPU_SET(cpu, &mut mask);
        if libc::sched_setaffinity(0, std::mem::size_of_val(&mask), &mask) != 0 {
            return Err(io::Error::last_os_error());
        }
    }
    let actual = current()?;
    // SAFETY: same checked index and a fresh kernel mask.
    if !unsafe { libc::CPU_ISSET(cpu, &actual) && libc::CPU_COUNT(&actual) == 1 } {
        return Err(io::Error::other("worker affinity readback failed"));
    }
    Ok(())
}

#[cfg(not(target_os = "linux"))]
fn pin(_: usize) -> io::Result<()> {
    Err(io::Error::other("AUDIOOS_WORKER_CPU requires Linux"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reject_invalid_placement() {
        configure(None).unwrap();
        for bad in ["", "-1", "+1", "1,2", " 1", "4294967296"] {
            assert!(configure(Some(OsStr::new(bad))).is_err());
        }
    }
}
