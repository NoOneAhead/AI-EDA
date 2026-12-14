from common_019 import OUT, TMP
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    page = b.new_page(viewport={"width": 1400, "height": 950}, offline=True)
    errors = []
    external = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on(
        "request",
        lambda req: external.append(req.url) if req.url.startswith("http") else None,
    )
    page.goto((OUT / "index.html").resolve().as_uri())
    assert not errors
    page.screenshot(path=str(TMP / "desktop.png"))
    page.set_default_timeout(9000)
    assert page.locator("#list option").count() > 34
    page.check("#priority")
    print(page.locator("#list option").count())
    assert page.locator("#list option").count() == 35
    page.fill("#net", "ADC")
    assert page.locator("#list option").count() == 17
    page.click("#zoom")
    page.select_option("#board", "E")
    for v in ["V", "J", "K", "cu", "G", "cut"]:
        page.select_option("#view", v)
    for v in ["sck", "pc", "hse_in", "hse_out", "pc_reverse", "usb"]:
        page.select_option("#sig", v)
    assert page.locator("#eye path").count() > 126
    page.set_viewport_size({"width": 390, "height": 844})
    page.evaluate("scrollTo(0,0)")
    page.screenshot(path=str(TMP / "mobile.png"))
    print(
        "mobile width",
        page.evaluate("document.documentElement.scrollWidth"),
        "errors",
        errors,
        "requests",
        external,
    )
    assert (
        not errors
        and not external
        and page.evaluate("document.documentElement.scrollWidth") <= 390
    )
    b.close()
