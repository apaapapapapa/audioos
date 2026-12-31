"""Short touch interaction check, including a real Target interruption and manual restart."""
import os
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from browser import preview
from rig import Capture, api, fixture, host, target, require, wait_for


def interact(page, url, down, sink):
    actions, errors = [], []

    def record(request):
        if request.url.endswith("/api/command"):
            actions.append(request.post_data_json)
        if request.url.endswith("/api/queue"):
            actions.append(request.post_data_json["index"])

    page.on("request", record)
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.goto(url)

    def tap(label):
        button = page.get_by_role("button", name=label, exact=True)
        expect(button).to_be_enabled()
        button.tap()

    def at(index, playing):
        expect(page.get_by_role("heading", name=f"V4-{index}", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="一時停止" if playing else "再生", exact=True)).to_be_enabled()
        status = api()
        require(status["trackId"] == index and status["playing"] == playing, status)
        return status

    expect(page.get_by_role("status")).to_have_text("接続中")
    page.get_by_role("button").filter(has_text="V4-2").tap()
    at(2, True)
    wait_for(lambda: sink.size > 0)
    tap("一時停止")
    paused = at(2, False)
    time.sleep(0.6)
    require(paused["elapsedMs"] > 0 and api() == paused, "Position moved during pause")
    tap("再生")
    at(2, True)
    wait_for(lambda: api()["elapsedMs"] > paused["elapsedMs"])
    tap("次の曲")
    at(3, True)
    tap("前の曲")
    at(2, True)
    tap("同期を休止")
    expect(page.get_by_role("status")).to_have_text("同期休止中")
    expect(page.get_by_role("button", name="停止", exact=True)).to_be_disabled()
    tap("再接続")
    expect(page.get_by_role("status")).to_have_text("接続中")
    at(2, True)
    print("Selection, pause, resume, next, previous and sync toggle passed")
    down.close()
    expect(page.get_by_text("音声出力が停止しました。", exact=False)).to_be_visible()
    require(at(2, False)["failed"], "Missing failure notification")
    with target(sink):
        time.sleep(1)
        require(at(2, False)["failed"], "Uncommanded restart")
        tap("再生")
        require(not at(2, True)["failed"], "Did not recover")
        tap("停止")
        require(at(1, False)["elapsedMs"] == 0, "Stop did not reset position")
        require(actions == [1, "pause", "play", 2, 1, "play", "stop"], actions)
        require(not errors, errors)
    print("Target failure visible, single manual restart, stop and position reset passed")


def main():
    with tempfile.TemporaryDirectory() as temp, ExitStack() as down:
        folder = Path(temp)
        paths = [fixture(folder, i, 30) for i in range(1, 4)]
        with Capture(folder) as sink:
            down.enter_context(target(sink))
            with host(paths), preview() as url, sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=os.getenv("V4_CHROMIUM") or None)
                print(f"Chromium {browser.version} / touch 768x1024")
                try:
                    interact(browser.new_page(viewport={"width": 768, "height": 1024}, has_touch=True),
                             url, down, sink)
                finally:
                    browser.close()
    print("V4_CONTROLS_PASS")


if __name__ == "__main__":
    main()
