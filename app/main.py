from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.routes import health, pages

BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(title="Supplier Exception Agent")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
app.include_router(health.router)
app.include_router(pages.router)
