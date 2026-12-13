"""Exercise the offline inspector in a disconnected headless browser."""

from playwright.sync_api import sync_playwright
from assembly_014 import OUT, read


def main():
    with sync_playwright() as runtime:
        try:
            browser = runtime.chromium.launch(headless=True)
        except Exception:
            browser = runtime.chromium.launch(channel="msedge", headless=True)
        for key in ["edge", "sense", "adc", "mcu"]:
            folder = OUT / key
            r = read(folder / "report.json")
            page = browser.new_page(
                viewport={"width": 1280, "height": 820}, offline=True
            )
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on(
                "request",
                lambda r: (
                    errors.append(r.url)
                    if r.url.startswith(("http:", "https:"))
                    else None
                ),
            )
            page.goto((folder / "index.html").resolve().as_uri())

            def frame():
                page.wait_for_function("!pending")
                return page.evaluate("C.toDataURL()")

            assert page.locator("#parts option").count() == r["instances"] + 1
            assert page.locator("#findings button").count() == r["counts"]["issues"]
            shots = {frame()}
            if key == "edge":
                page.screenshot(path=str(OUT / "preview.png"))
                assert page.locator("#measures button").count() == 3
                page.locator("#measures button").first.click()
                frame()
                assert page.evaluate("dimension.distance_um") == 850
                page.locator("#reset").click()
                page.locator("#case").uncheck()
                frame()
            for view in ["front", "top", "side", "iso"]:
                page.locator("#" + view).click()
                shots.add(frame())
            assert len(shots) == 4
            page.locator("#key").fill("J1")
            assert 1 < page.locator("#parts option").count() < r["instances"]
            page.locator("#parts").select_option("part/J1")
            assert "part/J1" in page.locator("#detail").inner_text()
            page.locator("#hide").click()
            assert page.evaluate("hidden.has('part/J1')")
            page.locator("#all").click()
            page.locator("#case").check()
            page.locator("#tools").check()
            page.locator("#cutv").fill("1,2,0.4")
            page.locator("#cut").check()
            shots.add(frame())
            assert "mm" in page.locator("#plane").inner_text()
            page.locator("#explode").fill("64")
            shots.add(frame())
            page.locator("#findings button").first.click()
            page.locator("#reset").click()
            assert len(shots) == 6 and not errors, errors
            page.close()
            print(key, "offline OK")
        browser.close()


if __name__ == "__main__":
    main()
