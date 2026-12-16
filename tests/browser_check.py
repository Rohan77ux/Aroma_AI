"""Run with Playwright after building frontend. All requests are intercepted."""

from playwright.sync_api import sync_playwright, expect
from urllib.parse import urlparse
from pathlib import Path
import mimetypes

root = Path("frontend/.next")
with sync_playwright() as p:
    browser = p.chromium.launch()
    tab = browser.new_page()
    tab.set_default_timeout(5000)
    state = {"signed": False, "history": True, "error": True}
    calls = []
    errors = []

    def mock(route):
        path = urlparse(route.request.url).path
        if path == "/":
            return route.fulfill(
                path=root / "server/app/index.html", content_type="text/html"
            )
        if path.startswith("/_next/static/"):
            return route.fulfill(
                path=root / path[7:],
                content_type=mimetypes.guess_type(path)[0]
                or "application/octet-stream",
            )
        method = route.request.method
        headers = {
            "Access-Control-Allow-Origin": "http://localhost:3000",
            "Access-Control-Allow-Credentials": "true",
            "Access-Control-Allow-Headers": "content-type",
            "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
        }
        if method == "OPTIONS":
            return route.fulfill(status=204, headers=headers)
        calls.append((method, path))
        if method == "DELETE" and path == "/sessions":
            state["history"] = False
        if path == "/chat/stream" and not state["error"]:
            return route.fulfill(
                headers=headers,
                body='{"type":"status","text":"Ready"}\n{"type":"text","text":"Test reply"}\n{"type":"done"}\n',
            )
        data = {
            "/auth/me": {"authenticated": True, "email": "test@example.org"},
            "/sessions": [
                {
                    "id": "abc",
                    "title": "Example conversation",
                    "created_at": "2026-10-01",
                }
            ]
            if state["history"]
            else [],
            "/chat/stream": {"detail": "private error"},
            "/mcp/servers": [],
        }.get(path, {})
        status = (
            401
            if path in ("/auth/me", "/auth/refresh") and not state["signed"]
            else 403
            if path == "/chat/stream"
            else 200
        )
        route.fulfill(status=status, headers=headers, json=data)

    tab.route("**/*", mock)
    tab.on("pageerror", lambda error: errors.append(str(error)))
    tab.goto("http://localhost:3000/")
    tab.get_by_label("Email Address").wait_for()
    assert tab.get_by_label("Password", exact=True).is_visible()
    assert ("POST", "/auth/refresh") in calls
    state["signed"] = True
    for width in [390, 768, 1200, 1440]:
        tab.set_viewport_size({"width": width, "height": 844})
        tab.reload()
        tab.get_by_label("Message", exact=True).wait_for()
        if width < 1024:
            tab.get_by_label("Open navigation").click()
        tab.get_by_role("button", name="Example conversation").wait_for()
        assert tab.get_by_role("textbox", name="Search history").is_visible()
        assert tab.evaluate("document.body.scrollWidth") <= width
        print("History and search", width)
    assert not tab.locator("button:visible").evaluate_all(
        "els=>els.filter(e=>!e.innerText.trim()&&!e.title&&!e.ariaLabel).length"
    )
    box = tab.get_by_label("Message", exact=True)
    box.fill("mock")
    box.press("Enter")
    tab.get_by_label("Dismiss").wait_for()
    expect(box).to_have_value("mock")
    assert "private error" not in tab.locator("body").inner_text()
    state["error"] = False
    box.press("Enter")
    tab.get_by_text("Test reply", exact=True).wait_for()
    tab.get_by_role("button", name="MCP Servers").click()
    tab.get_by_role("dialog").wait_for()
    tab.keyboard.press("Escape")
    tab.get_by_role("dialog").wait_for(state="detached")
    tab.on("dialog", lambda dialog: dialog.accept())
    tab.get_by_role("button", name="Clear history").click()
    tab.get_by_role("button", name="Example conversation").wait_for(state="detached")
    assert ("DELETE", "/sessions") in calls
    assert not errors, errors
    browser.close()
    print("Browser regression checks passed")
