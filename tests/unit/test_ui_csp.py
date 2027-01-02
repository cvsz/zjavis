"""The real UI's assets must load under the application's CSP."""

import re

import pytest
from httpx import ASGITransport, AsyncClient

from jarvis.api.main import create_app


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
        assert not re.search(r"<style|\s(?:style|on\w+)=", response.text)
        assert not re.search(r"<script\s*>", response.text)
        for suffix, mime in (("js", "javascript"), ("css", "text/css")):
            url = f"/ui/assets/{page}.{suffix}"
            assert url in response.text
            asset = await client.get(url)
            assert asset.status_code == 200
            assert mime in asset.headers["content-type"]
            if suffix == "js":
                assert not re.search(r"\s(?:style|on\w+)=", asset.text)
                if page == "dashboard":
                    assert "addEventListener('click'" in asset.text
                    assert "data-action=" in asset.text
        assert (await client.get("/ui/assets/unknown.js")).status_code == 404
        if page == "login":
            assert 'method="post"' in response.text
