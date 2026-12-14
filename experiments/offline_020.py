"""Browser-only regression, no network, no external assets."""

from common_020 import OUT, TMP, digest, save
from playwright.sync_api import sync_playwright


def main():
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        page = b.new_page(viewport={"width": 1320, "height": 960}, offline=True)
        errors = []
        external = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on(
            "request",
            lambda r: external.append(r.url) if r.url.startswith("http") else None,
        )
        page.goto((OUT / "index.html").resolve().as_uri())
        page.set_default_timeout(5000)
        assert not errors, errors
        assert "43.284" in page.locator("#stats").inner_text()
        page.screenshot(path=str(TMP / "desktop.png"))
        total = 0
        for board in ["p00", "linear", *"ABCDE", "p06"]:
            page.select_option("#board", board)
            for view in ["t", "i", "j", "w", "z"]:
                page.select_option("#view", view)
                if view != "z":
                    page.select_option("#layer", "2")
                assert page.evaluate(
                    "document.getElementById('map').getContext('2d').getImageData(550,330,1,1).data[3]>0"
                )
                total += 1
            page.uncheck("#mark")
            page.check("#mark")
        page.select_option("#view", "t")
        page.select_option("#layer", "1")
        page.set_viewport_size({"width": 390, "height": 844})
        page.evaluate("scrollTo(0,0)")
        width = page.evaluate("document.documentElement.scrollWidth")
        page.screenshot(path=str(TMP / "mobile.png"))
        print(total, errors, external, width)
        assert not errors and not external and width <= 390
        b.close()
        save(
            OUT / "offline.json",
            dict(
                html=digest(OUT / "index.html"),
                mobile_width=width,
                views=total,
                requests=external,
                errors=errors,
            ),
        )


if __name__ == "__main__":
    main()
