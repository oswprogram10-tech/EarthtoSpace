"""Headless smoke tests and screenshot export, offline."""

import hashlib
import json
import shutil
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hist_map_prep_01"))
from overlay import table


def test(root, shots):
    shots.mkdir(exist_ok=True, parents=True)
    results = []

    def check(name, condition, evidence=""):
        assert condition, name
        results.append({"test": name, "result": "PASS", "evidence": evidence})

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=shutil.which("chromium"), args=["--no-sandbox"]
        )
        page = browser.new_page(viewport={"width": 1720, "height": 960}, offline=True)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route(
            "http://localhost:3179/",
            lambda route: route.fulfill(
                path=str(root / "index.html"), content_type="text/html; charset=utf-8"
            ),
        )
        page.goto("http://localhost:3179/")

        def repaint():
            page.evaluate(
                "()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))"
            )

        repaint()
        print("initial errors", errors, flush=True)
        check("offline catalog", "215" in page.inner_text("#info"))
        hashes = set()
        for i, name in enumerate(
            [
                "polities",
                "control",
                "relations",
                "claims",
                "difference",
                "split",
                "confidence",
                "gaps",
            ]
        ):
            page.select_option("#layer", str(i))
            repaint()
            p = shots / f"{i + 1:02d}_{name}.png"
            page.screenshot(path=str(p))
            hashes.add(hashlib.sha256(page.locator("canvas").screenshot()).hexdigest())
        check("distinct layers", len(hashes) == 8, len(hashes))
        page.select_option("#layer", "4")
        page.fill("#q", "826")
        page.locator(".result").filter(has_text="라인란트").first.click()
        repaint()
        check("UID split", "SPLIT_REQUIRED" in page.inner_text("#info"))
        page.screenshot(path=str(shots / "09_rhineland.png"))
        page.click("#clear")
        page.select_option("#layer", "0")
        for label, expected, filename in [
            ("베를린", "H118", "10_berlin"),
            ("모나코", "UNKNOWN", "11_monaco"),
            ("라인란트", "HHOM", "12_rhine"),
        ]:
            page.get_by_role("button", name=label, exact=True).click()
            repaint()
            check(label, expected in page.inner_text("#info"))
            page.screenshot(path=str(shots / (filename + ".png")))
            page.click("#clear")
        page.select_option("#filter", "shared")
        check("shared filter", page.locator("#list button").count() == 51)
        page.select_option("#filter", "split")
        check("split filter", page.locator("#list button").count() == 395)
        page.click("#clear")
        page.select_option("#nation", "H005")
        check("entity search", page.locator("#list button").count() > 0)
        page.fill("#q", "서울")
        page.locator("#list button").first.click()
        repaint()
        page.click("#clear")
        page.locator("#c").click()
        check(
            "center pick",
            "2126" in page.inner_text("#info") and "조선" in page.inner_text("#info"),
        )
        page.fill("#note", "경계 검토 요청")
        with page.expect_download() as download:
            page.click("#save")
        patch = json.loads(download.value.path().read_text())
        check(
            "proposal download",
            patch["review_only"]
            and patch["proposals"]
            == [{"province_uid": 2126, "note": "경계 검토 요청"}],
        )
        page.reload()
        page.fill("#q", "서울")
        page.locator("#list button").first.click()
        check("memo persistence", page.input_value("#note") == "경계 검토 요청")
        page.click("#plus")
        page.click("#minus")
        page.locator("#c").hover()
        page.mouse.down()
        page.mouse.move(450, 510, steps=4)
        page.mouse.up()
        page.mouse.wheel(0, -100)
        repaint()
        check("pan and zoom", page.evaluate("z>1 && ox<0"))
        page.set_viewport_size({"width": 390, "height": 844})
        repaint()
        check(
            "mobile width", page.evaluate("document.documentElement.scrollWidth<=390")
        )
        check("no browser errors", not errors, str(errors))
        browser.close()
    table(shots.parent / "VIEWER_TESTS.csv", results)
    print(len(results), "PASS")


if __name__ == "__main__":
    test(*map(Path, sys.argv[1:]))
