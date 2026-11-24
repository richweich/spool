"""Public API, served under /api. The web app's proxy forwards the browser's /api/* here.

Probes (/healthz, /readyz) and /metrics stay outside /api on purpose: they are for the
orchestrator and Prometheus, and the web proxy never exposes them to the internet.
"""

from fastapi import APIRouter
from pydantic import BaseModel

from store_api import __version__

router = APIRouter(prefix="/api")


class VersionInfo(BaseModel):
    name: str
    version: str


@router.get("/version")
async def version() -> VersionInfo:
    return VersionInfo(name="store-api", version=__version__)
