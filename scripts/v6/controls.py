"""V6 touch controls against the packaged Host-only and Target, with paced virtual ALSA."""

import os
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "v4"))
from browser import preview
from rig import Capture, api, fixture, host, require, target, wait_for


def exercise(page, url, paths):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url)
    expect(page.get_by_role("status")).to_have_text("接続中")

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def press(name):
        button(name).tap()

    def select(name, mode):
        press(name)
        expect(button(name)).to_have_attribute("aria-pressed", "true")
        require(api()["sourceMode"] == mode, api())

    expect(button("逐次再生")).to_have_attribute("aria-pressed", "true")
    for width in (375, 768, 1024):
        page.set_viewport_size({"width": width, "height": 880})
        require(page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width)
    select("1曲をRAMに", "track")
    press("再生")
    expect(button("一時停止")).to_be_enabled()
    expect(button("アルバムをRAMに")).to_be_disabled()
    require(api()["memoryBytes"] == paths[0].stat().st_size - 44, api())
    wait_for(lambda: api()["elapsedMs"] > 0)
    press("一時停止")
    expect(button("再生")).to_be_enabled()
    expect(button("逐次再生")).to_be_disabled()
    press("停止")
    expect(button("逐次再生")).to_be_enabled()
    require(api()["memoryBytes"] == 0, api())

    select("アルバムをRAMに", "album")
    page.get_by_role("button").filter(has_text="V4-2").tap()
    expect(button("一時停止")).to_be_enabled()
    require(api()["memoryBytes"] == sum(path.stat().st_size - 44 for path in paths), api())
    for path in paths:
        path.unlink()
    page.reload()
    expect(button("アルバムをRAMに")).to_have_attribute("aria-pressed", "true")
    press("前の曲")
    expect(page.get_by_role("heading", name="V4-1", exact=True)).to_be_visible()
    wait_for(lambda: api()["elapsedMs"] > 0)
    require(api()["playing"] and not api()["failed"], api())
    press("停止")
    select("逐次再生", "streaming")
    require(api()["memoryBytes"] == 0 and not errors, errors)
    print("V6 touch: three sources, change lock, pause, stop, reconnect and offline album skip passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        paths = [fixture(folder, i, 8) for i in range(1, 4)]
        with Capture(folder) as sink, target(sink), host(paths), preview() as url, sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("V4_CHROMIUM") or None)
            try:
                exercise(browser.new_page(has_touch=True), url, paths)
            finally:
                browser.close()
