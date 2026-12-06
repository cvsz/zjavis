"""Unit tests for the Phase 10 web UI route handlers and templates."""

from __future__ import annotations

from jarvis.ui.routes import TEMPLATES_DIR


class TestTemplates:
    """Template existence and validity checks."""

    def test_login_template_exists(self) -> None:
        """login.html must exist on disk."""
        assert (TEMPLATES_DIR / "login.html").is_file()

    def test_dashboard_template_exists(self) -> None:
        """dashboard.html must exist on disk."""
        assert (TEMPLATES_DIR / "dashboard.html").is_file()

    def test_templates_are_valid_html_snippets(self) -> None:
        """Templates must be well-formed HTML snippets."""
        html = (TEMPLATES_DIR / "login.html").read_text(encoding="utf-8")
        stripped = html.strip()
        assert stripped.startswith("<!DOCTYPE html>")
        assert "<html" in stripped
        assert stripped.endswith("</html>")

    def test_routes_module_importable(self) -> None:
        """jarvis.ui.routes must be importable."""
        from jarvis.ui import routes

        assert routes.router is not None
        assert TEMPLATES_DIR.is_dir()
