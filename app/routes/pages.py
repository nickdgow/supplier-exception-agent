from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.config import get_settings
from app.templating import templates

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def queue(request: Request) -> HTMLResponse:
    """Screen 1 (PRD §8b): exceptions sorted by build risk. Empty until the pipeline exists."""
    return templates.TemplateResponse(
        request,
        "queue.html",
        {"exceptions": [], "sim_date": get_settings().sim_date},
    )
