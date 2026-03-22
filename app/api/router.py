from fastapi import APIRouter

from app.api.jobs import router as jobs_router
from app.api.stats import router as stats_router
from app.api.webhooks import router as webhooks_router

api_router = APIRouter()
api_router.include_router(jobs_router)
api_router.include_router(stats_router)
api_router.include_router(webhooks_router)
