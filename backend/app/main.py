from fastapi import FastAPI

from app.api.routes import router

app = FastAPI(
    title="Jeonju Best Restaurant API",
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)
app.include_router(router)
