from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.csrf import generate_csrf_token

dashboard_router = APIRouter(tags=["dashboard"])

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


@dashboard_router.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """Job list and upload form."""
    return templates.TemplateResponse(
        request, "index.html", {"csrf_token": generate_csrf_token()}
    )


@dashboard_router.get("/jobs/{job_id}", response_class=HTMLResponse)
async def job_detail(request: Request, job_id: str):
    """Single job detail page."""
    return templates.TemplateResponse(
        request, "job_detail.html", {"job_id": job_id}
    )


@dashboard_router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    """Login page."""
    return templates.TemplateResponse(
        request, "login.html", {"csrf_token": generate_csrf_token()}
    )


@dashboard_router.get("/register", response_class=HTMLResponse)
async def register_page(request: Request):
    """Registration page."""
    return templates.TemplateResponse(
        request, "register.html", {"csrf_token": generate_csrf_token()}
    )


@dashboard_router.get("/setup", response_class=HTMLResponse)
async def setup_page(request: Request):
    """API key setup page."""
    return templates.TemplateResponse(
        request, "setup.html", {"csrf_token": generate_csrf_token()}
    )


@dashboard_router.get("/stats", response_class=HTMLResponse)
async def stats_page(request: Request):
    """Compression statistics dashboard."""
    return templates.TemplateResponse(request, "stats.html")
