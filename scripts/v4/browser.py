"""Control the production PWA in a touch browser. Only the browser goes offline."""

import argparse
import os
import signal
import socket
import subprocess
import tempfile
import time
import urllib.request
from contextlib import contextmanager, suppress
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from rig import BPS, ROOT, Capture, api, check_lan, fixture, host, require, target, wait_for


@contextmanager
def preview():
    # Use a fresh endpoint so a stale preview cannot satisfy the readiness check.
    with socket.create_server(("127.0.0.1", 0)) as probe:
        port = probe.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    cmd = [str(ROOT / "node_modules/.bin/vp"), "preview", "--host", "127.0.0.1", "--port", str(port), "--strictPort"]

    def ready():
        require(proc.poll() is None, "Preview stopped")
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                return response.status == 200
        except OSError:
            return False

    def closed():
        with socket.socket() as sock:
            return sock.connect_ex(("127.0.0.1", port)) != 0

    with subprocess.Popen(cmd, cwd=ROOT, start_new_session=True) as proc:
        try:
            wait_for(ready, timeout=20)
            yield url
        finally:
            # vp spawns a separate Vite process which can outlive its launcher.
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            wait_for(closed)


def exercise(browser, url, paths, capture, offline, seconds):
    print(f"Chromium {browser.version} / touch 1024x768 / disconnect {offline}s")
    ctx = browser.new_context(viewport={"width": 1024, "height": 768}, has_touch=True)
    page = ctx.new_page()
    faults, mutations, streams = [], [], []
    page.on("pageerror", lambda err: faults.append(str(err)))

    def request(req):
        if req.method != "GET" and "/api/" in req.url:
            mutations.append(req.method)
        if req.url.endswith("/api/events"):
            streams.append(time.monotonic())

    page.on("request", request)
    page.goto(url)
    state = page.get_by_role("status")
    search = page.get_by_role("searchbox")
    first = page.get_by_role("button").filter(has_text="V4-1")
    expect(state).to_have_text("接続中")
    expect(page.get_by_text("Host → Target · ALSA", exact=True)).to_be_visible()
    search.fill("V4-1")
    expect(first).to_have_count(1)
    first.tap()
    search.clear()
    pause = page.get_by_role("button", name="一時停止", exact=True)
    expect(pause).to_be_enabled()
    wait_for(lambda: capture.size > 0)
    require(api()["trackId"] == 1 and mutations == ["PUT"], "Wrong selection")
    ctx.set_offline(True)
    expect(state).to_have_text("未接続")
    expect(pause).to_be_disabled()
    search.fill("V4-3")
    third = page.get_by_role("button").filter(has_text="V4-3")
    expect(third).to_be_disabled()
    search.clear()
    require(not page.evaluate("navigator.onLine"), "Browser still online")
    count = len(streams)
    start = time.monotonic()
    seen = []
    while True:
        elapsed = time.monotonic() - start
        snapshot = api()
        require(snapshot["playing"] and not snapshot["failed"], snapshot)
        track = snapshot["trackId"]
        if not seen or track != seen[-1]:
            print(f"Offline +{elapsed:.2f}s: track={track} position={snapshot['elapsedMs']}ms")
            seen.append(track)
        if elapsed >= offline:
            break
        page.wait_for_timeout(min(5000 if offline >= 1800 else 250, (offline - elapsed) * 1000))
    expect(state).to_have_text("未接続")
    require(not page.evaluate("navigator.onLine") and len(streams) == count, "Reconnected early")
    require(seen == [1, 2, 3], f"Unexpected offline progression: {seen}")
    duration = time.monotonic() - start
    ctx.set_offline(False)
    expect(state).to_have_text("接続中", timeout=12000)
    expect(page.get_by_role("heading", name="V4-3", exact=True)).to_be_visible()
    expect(third).to_have_attribute("aria-current", "true")
    expect(pause).to_be_enabled()
    progress = int(page.get_by_role("progressbar").evaluate("node => node.value"))
    current = api()
    actual = int((capture.size / BPS - 2 * seconds) * 1000)
    require(current["trackId"] == 3 and current["playing"] and not current["failed"], current)
    require(len(streams) > count and mutations == ["PUT"], f"Unexpected commands: {mutations}")
    require(
        max(progress, current["elapsedMs"], actual) - min(progress, current["elapsedMs"], actual) <= 1000,
        f"Playback clocks disagree: {progress}, {current}, {actual}",
    )
    print(
        f"Reconnect after {duration:.3f}s: track=3 playing, UI={progress}ms "
        f"Host={current['elapsedMs']}ms PCM={actual}ms, replayed commands=0"
    )
    wait_for(lambda: not api()["playing"], timeout=75)
    final = api()
    require(not final["failed"] and final["trackId"] == 3 and final["elapsedMs"] == final["durationMs"], final)
    expect(page.get_by_text("FINISHED", exact=True)).to_be_visible()
    capture.compare(paths)
    require(not faults and mutations == ["PUT"], (faults, mutations))
    ctx.close()


def run(smoke):
    if not smoke:
        check_lan()
    seconds, offline, tail = (4, 11, 8) if smoke else (600, 1800, 630)
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        paths = [fixture(folder, i, length) for i, length in enumerate((seconds, seconds, tail), 1)]
        with Capture(folder) as sink, target(sink), host(paths), preview() as url, sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("V4_CHROMIUM") or None)
            try:
                exercise(browser, url, paths, sink, offline, seconds)
            finally:
                browser.close()
    print("Browser smoke passed (not V4)" if smoke else "V4_BROWSER_PASS")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--smoke", action="store_true", help="11-second loopback development check")
    run(cli.parse_args().smoke)
