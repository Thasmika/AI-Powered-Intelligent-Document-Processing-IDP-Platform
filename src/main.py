from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from src.config import settings
from src.database.session import engine
from src.database import models
from src.database.migrations import run_migrations

# IMPORTANT: Create all DB tables BEFORE importing routes,
# because routes.py calls restore_documents_from_disk() at import time.
models.Base.metadata.create_all(bind=engine)

# v1.1.0: zero-downtime column migration (adds `warehouse` to existing DBs)
run_migrations(engine)

# Seed default system admin account if none exists
from src.database.session import SessionLocal
from src.auth.service import seed_default_admin
from src.auth.api_keys import seed_preset_api_keys
_startup_db = SessionLocal()
try:
    seed_default_admin(_startup_db)
    seed_preset_api_keys(_startup_db)
finally:
    _startup_db.close()

# Now it is safe to import routers (disk recovery runs here)
from src.api.routes import router as api_router
from src.api.auth_routes import router as auth_router
from src.api.pod_routes import router as pod_router
from src.api.driver_pod_routes import router as driver_pod_router
from src.api.external_routes import external_router, admin_router as api_key_admin_router

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
)

# Enable CORS for frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Log every unhandled error with a full traceback and return a readable JSON
# message instead of a bare "Internal Server Error" page.
import logging
import traceback
from fastapi import Request
from fastapi.responses import JSONResponse

_logger = logging.getLogger("efl_idp")

@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    _logger.error("Unhandled error on %s %s:\n%s", request.method, request.url.path,
                  "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
    return JSONResponse(
        status_code=500,
        content={"detail": f"Server error while handling {request.url.path}: {type(exc).__name__}. "
                           "The error has been logged on the server."},
    )

app.include_router(api_router, prefix="/api/v1")
app.include_router(auth_router, prefix="/api/v1")
app.include_router(pod_router, prefix="/api/v1")
app.include_router(driver_pod_router, prefix="/api/v1")
app.include_router(external_router, prefix="/api/v1")
app.include_router(api_key_admin_router, prefix="/api/v1")

# Short driver link: /driver?k=<key>  ->  mobile upload page (no login)
from fastapi.responses import RedirectResponse

@app.get("/driver", include_in_schema=False)
def driver_link_redirect(request: Request):
    qs = request.url.query
    return RedirectResponse(url=f"/driver-pod.html{'?' + qs if qs else ''}", status_code=307)

@app.get("/health")
def health_check():
    return {"status": "healthy"}

import os
if not os.path.exists("static"):
    os.makedirs("static")
app.mount("/", StaticFiles(directory="static", html=True), name="static")
