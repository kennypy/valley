from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.csrf import generate_csrf_token

dashboard_router = APIRouter(tags=["dashboard"])

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def _ctx(request: Request, **extra) -> dict:
    """Build template context with CSP nonce passed explicitly."""
    return {"csp_nonce": getattr(request.state, "csp_nonce", ""), **extra}


@dashboard_router.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """Job list and upload form."""
    return templates.TemplateResponse(
        request, "index.html", _ctx(request, csrf_token=generate_csrf_token())
    )


@dashboard_router.get("/jobs/{job_id}", response_class=HTMLResponse)
async def job_detail(request: Request, job_id: str):
    """Single job detail page."""
    return templates.TemplateResponse(request, "job_detail.html", _ctx(request, job_id=job_id))


@dashboard_router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    """Login page."""
    return templates.TemplateResponse(
        request, "login.html", _ctx(request, csrf_token=generate_csrf_token())
    )


@dashboard_router.get("/register", response_class=HTMLResponse)
async def register_page(request: Request):
    """Registration page."""
    return templates.TemplateResponse(
        request, "register.html", _ctx(request, csrf_token=generate_csrf_token())
    )


@dashboard_router.get("/setup", response_class=HTMLResponse)
async def setup_page(request: Request):
    """API key setup page."""
    return templates.TemplateResponse(
        request, "setup.html", _ctx(request, csrf_token=generate_csrf_token())
    )


@dashboard_router.get("/stats", response_class=HTMLResponse)
async def stats_page(request: Request):
    """Compression statistics dashboard."""
    return templates.TemplateResponse(request, "stats.html", _ctx(request))


@dashboard_router.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request):
    """Admin dashboard overview."""
    return templates.TemplateResponse(
        request, "admin.html", _ctx(request, csrf_token=generate_csrf_token())
    )


@dashboard_router.get("/admin/users", response_class=HTMLResponse)
async def admin_users_page(request: Request):
    """Admin user management page."""
    return templates.TemplateResponse(
        request, "admin_users.html", _ctx(request, csrf_token=generate_csrf_token())
    )


@dashboard_router.get("/admin/orgs", response_class=HTMLResponse)
async def admin_orgs_page(request: Request):
    """Admin organization management page."""
    return templates.TemplateResponse(
        request, "admin_orgs.html", _ctx(request, csrf_token=generate_csrf_token())
    )
