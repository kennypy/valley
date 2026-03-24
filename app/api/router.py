from fastapi import APIRouter

from app.api.accounts import router as accounts_router
from app.api.admin import router as admin_router
from app.api.jobs import router as jobs_router
from app.api.organizations import router as orgs_router
from app.api.stats import router as stats_router
from app.api.webhooks import router as webhooks_router

api_router = APIRouter()
api_router.include_router(accounts_router)
api_router.include_router(admin_router)
api_router.include_router(jobs_router)
api_router.include_router(orgs_router)
api_router.include_router(stats_router)
api_router.include_router(webhooks_router)
