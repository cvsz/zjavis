"""Phase 10 web UI route handlers.

Server-rendered login and dashboard pages for the JARVIS operator UI.
These routes are intentionally simple, stateless, and read-only: they
serve HTML templates and perform no mutations. They are registered in
``src/jarvis/api/main.py`` via :func:`create_app`.

All templates live in ``src/jarvis/ui/templates/`` and are resolved
against ``TEMPLATES_DIR`` using :func:`validate_safe_path` to prevent
path traversal.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, RedirectResponse

from jarvis.core.security import validate_safe_path

router = APIRouter(tags=["ui"])

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


def _render(template_name: str) -> HTMLResponse:
    """Read a template file and return it as an HTML response.

    Args:
        template_name: Template filename (e.g. ``login.html``).

    Returns:
        An :class:`HTMLResponse` containing the template contents.

    Raises:
        FileNotFoundError: If the template does not exist.
    """
    safe_path = validate_safe_path(str(TEMPLATES_DIR), template_name)
    html = Path(safe_path).read_text(encoding="utf-8")
    return HTMLResponse(content=html)


@router.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    """Redirect the root path to the dashboard."""
    return RedirectResponse(url="/dashboard")


@router.get("/login", response_class=HTMLResponse, include_in_schema=False)
async def login_page() -> HTMLResponse:
    """Render the login page."""
    return _render("login.html")


@router.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
async def dashboard() -> HTMLResponse:
    """Render the operator dashboard."""
    return _render("dashboard.html")
