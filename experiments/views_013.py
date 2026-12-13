"""Local offline report QA. Optional Python Playwright + Chromium or installed Edge."""

import json
import xml.etree.ElementTree as ET
from playwright.sync_api import sync_playwright
from review_013 import OUT, load, sha


def main():
    with sync_playwright() as runtime:
        try:
            browser = runtime.chromium.launch(headless=True)
        except Exception:
            browser = runtime.chromium.launch(channel="msedge", headless=True)
        pages = sorted((OUT / "reports").glob("*/index.html"))
        assert len(pages) == 3
        for path in pages:
            errors = []
            page = browser.new_page(
                viewport={"width": 1300, "height": 880}, offline=True
            )
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on(
                "request",
                lambda r: (
                    errors.append(r.url)
                    if r.url.startswith(("https:", "http:"))
                    else None
                ),
            )
            page.goto(path.resolve().as_uri())
            file = path.parent / "review.json"
            assert sha(file) == (file.parent / "review.sha256").read_text()
            data = load(file)
            assert (
                json.loads(page.locator("#data").text_content())["summary"]
                == data["summary"]
            )
            assert page.locator("#layer").input_value() == "B_Cu.gbr"
            assert page.locator("tbody tr").count() == len(data["changes"])
            for name in ["changes", "impact", "pcb"]:
                root = ET.parse(path.parent / (name + ".svg")).getroot()
                assert root.tag.endswith("svg")
            page.select_option("#net", "GND")
            page.check("#hide")
            page.check("#xor")
            assert page.locator(".xor:not(.hide)").count() > 0
            box = page.locator("svg").get_attribute("viewBox")
            page.click("#focus")
            assert page.locator("svg").get_attribute("viewBox") != box
            page.click("#reset")
            page.fill("#filter", "film/B_Cu.gbr")
            assert page.locator("tbody tr").count() == 1
            assert not errors, errors
            print(path.parent.name, "offline, links, filters, SVG and zoom OK")
            page.close()
        browser.close()


if __name__ == "__main__":
    main()
