"""Standalone preview and mountable Checkpoint 2 routes."""
from functools import lru_cache

from fastapi import APIRouter, FastAPI
from fastapi.staticfiles import StaticFiles

from eqt.config import ROOT
from eqt.data.db import connect
from eqt.data.xray import snapshot

router = APIRouter()


@router.get("/api/catalog")
@lru_cache(maxsize=1)
def catalog():
    with connect() as con:
        return snapshot(con)


def install(host: FastAPI):
    host.include_router(router)
    host.mount("/catalog", StaticFiles(directory=ROOT / "eqt/web/xray", html=True))


app = FastAPI(docs_url=None, redoc_url=None)
install(app)
