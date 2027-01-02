"""The real UI's assets must load under the application's CSP."""

import re
from html.parser import HTMLParser

import pytest
from httpx import ASGITransport, AsyncClient

from jarvis.api.main import create_app


class CSPMarkupParser(HTMLParser):
    """Inspect parsed HTML tags/attributes rather than filter text patterns."""

    def __init__(self):
        super().__init__()
        self.in_script = False

    def handle_starttag(self, tag, attrs):
        assert tag != "style"
        for name, _ in attrs:
            assert name != "style" and not name.startswith("on")
        if tag == "script":
            sources = [value for name, value in attrs if name == "src"]
            assert sources in (["/ui/assets/login.js"], ["/ui/assets/dashboard.js"])
            self.in_script = True

    def handle_startendtag(self, tag, attrs):
        assert tag != "script", "Script tags require an explicit closing tag"
        self.handle_starttag(tag, attrs)

    def handle_data(self, data):
        if self.in_script:
            assert not data.strip(), "Unexpected inline script body"

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_script = False


def assert_safe_markup(markup: str) -> None:
    parser = CSPMarkupParser()
    parser.feed(markup)
    parser.close()
    assert not parser.in_script


@pytest.mark.parametrize(
    "markup",
    [
        "<SCRIPT>alert(1)</SCRIPT>",
        "<script TYPE='text/javascript'>alert(1)</script>",
        "<STYLE>body { color: red }</STYLE>",
        "<button OnClick = 'fixture()'>Test</button>",
        "<div STYLE = 'color: red'>Test</div>",
        "<script src='/ui/assets/login.js'>unexpected()</script>",
    ],
)
def test_csp_markup_rejects_inline_case_and_attribute_variants(markup):
    with pytest.raises(AssertionError):
        assert_safe_markup(markup)


def test_csp_markup_accepts_external_script_and_stylesheet():
    assert_safe_markup(
        '<SCRIPT defer SRC="/ui/assets/login.js"></SCRIPT><link rel="stylesheet" href="/ui/assets/login.css">'
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("page", ["login", "dashboard"])
async def test_external_assets_under_strict_csp(page):
    async with AsyncClient(
        transport=ASGITransport(app=create_app()), base_url="http://test"
    ) as client:
        response = await client.get(f"/{page}")
        assert response.status_code == 200
        csp = response.headers["content-security-policy"]
        assert "default-src 'self'" in csp
        assert "'unsafe-inline'" not in csp and "'unsafe-eval'" not in csp
        assert_safe_markup(response.text)
        for suffix, mime in (("js", "javascript"), ("css", "text/css")):
            url = f"/ui/assets/{page}.{suffix}"
            assert url in response.text
            asset = await client.get(url)
            assert asset.status_code == 200
            assert mime in asset.headers["content-type"]
            if suffix == "js":
                assert not re.search(
                    r"\s(?:style|on\w+)\s*=", asset.text, re.IGNORECASE
                )
                if page == "dashboard":
                    assert "addEventListener('click'" in asset.text
                    assert "data-action=" in asset.text
        assert (await client.get("/ui/assets/unknown.js")).status_code == 404
        if page == "login":
            assert 'method="post"' in response.text


@pytest.mark.asyncio
async def test_asset_path_is_fixed_at_module_initialization(monkeypatch):
    """Route names must never be composed into a filesystem path at request time."""
    from pathlib import Path

    from fastapi import HTTPException

    from jarvis.ui import routes

    class NoRequestPathJoin:
        def __truediv__(self, value):
            raise AssertionError("request-time asset path construction")

    expected = Path(routes.__file__).resolve().parent / "assets" / "login.js"
    monkeypatch.setattr(routes, "_ASSETS_DIR", NoRequestPathJoin())
    response = await routes.ui_asset("login.js")
    assert response.path == expected
    for bad in ("../routes.py", "unknown.js", "/etc/passwd", "LOGIN.JS"):
        with pytest.raises(HTTPException) as error:
            await routes.ui_asset(bad)
        assert error.value.status_code == 404
