from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_session

router = APIRouter()


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/healthz/db")
def healthz_db(session: Annotated[Session, Depends(get_session)]) -> dict[str, str]:
    session.execute(text("select 1"))
    return {"status": "ok", "db": "ok"}
