import psycopg
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from app.error_handlers import database_unavailable_handler, request_validation_handler
from app.api import router
from app.database import get_connection
from app.schemas import ErrorResponse


app = FastAPI(
    title="Risk Metrics Calculator",
    description="API расчёта риск-метрик гипотетических сделок",
    version="0.1.0",
)

app.add_exception_handler(
    RequestValidationError,
    request_validation_handler,
)

app.add_exception_handler(psycopg.OperationalError, database_unavailable_handler)
app.add_exception_handler(psycopg.InterfaceError, database_unavailable_handler)

app.include_router(router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready", responses={503: {"model": ErrorResponse}})
def ready() -> dict[str, str]:
    with get_connection() as connection:
        connection.execute("SELECT 1").fetchone()
    return {"status": "ok"}
