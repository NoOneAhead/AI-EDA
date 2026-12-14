"""Release-audit helper. All rendering is local. No service or instrument access."""

from hashlib import sha256
from lab_015 import OUT, read, lab, SPEC, SEAL
from boards_014 import verify_exchange
from playwright.sync_api import sync_playwright


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    ids = {}
    for key in [
        "capture",
        "prediction",
        "deviation",
        "plan",
        "overlay",
        "dimensions",
        "fixture",
    ]:
        path = OUT / key
        sig = (path / "review.sha256").read_text(encoding="ascii")
        assert sig == digest(
            path / ("report.json" if key == "fixture" else "record.json")
        )
        ids[key] = sig
    comparison = read(OUT / "deviation/record.json")
    assert comparison["provenance"]["observation"] == ids["capture"]
    assert comparison["provenance"]["prediction"] == ids["prediction"]
    assert comparison["html_sha256"] == digest(OUT / "deviation/review.html")
    assert read(OUT / "dimensions/record.json")["table_sha256"] == digest(
        OUT / "dimensions-input.json"
    )
    assert lab("replay", record=OUT / "capture")["status"] == "reproduced"
    assert lab("validate", record=OUT / "overlay")["reproduced"]
    assert read(OUT / "overlay/record.json")["hardware_verified"] is False
    print(verify_exchange(OUT / "fixture"))
    results = read(OUT / "accuracy.json")
    assert results["protocol_sha256"] == SEAL
    for family, n in [
        ("diagnosis", 76),
        ("fits", 44),
        ("perturbations", 28),
        ("waves", 16),
    ]:
        assert len(results[family]) == n
    assert [(x["fault"], x["severity"]) for x in results["diagnosis"]] == [
        (f, s)
        for f in SPEC["diagnosis"]["faults"]
        for s in SPEC["diagnosis"]["severity"]
    ]
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True)
        except Exception:
            browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 820}, offline=True)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on(
            "request",
            lambda r: (
                errors.append(r.url) if r.url.startswith(("http:", "https:")) else None
            ),
        )
        page.goto((OUT / "deviation/review.html").resolve().as_uri())
        assert page.locator("polyline").count() == 3
        assert "deviation" in page.locator("pre").inner_text()
        page.goto((OUT / "fixture/index.html").resolve().as_uri())
        page.locator("#iso").click()
        page.locator("#side").click()
        page.wait_for_timeout(100)
        assert not errors, errors
        browser.close()
    print(
        "Hash links, raw replay, held-out revalidation, fixture meshes and offline pages OK"
    )


if __name__ == "__main__":
    main()
