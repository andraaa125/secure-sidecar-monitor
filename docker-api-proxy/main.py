from contextlib import asynccontextmanager

from docker.errors import DockerException, NotFound
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from requests.exceptions import RequestException

from config import ProxyConfig
from docker_gateway import DockerGateway


@asynccontextmanager
async def lifespan(app: FastAPI):
    config = ProxyConfig.from_env()

    app.state.gateway = DockerGateway(config)

    try:
        yield
    finally:
        app.state.gateway.close()


app = FastAPI(
    title="Restricted Docker API Proxy",
    version="1.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan
)


ALLOWED_PATHS = frozenset({
    "/state",
    "/events",
    "/logs"
})


@app.middleware("http")
async def restrict_requests(request: Request, call_next):
    if request.url.path not in ALLOWED_PATHS:
        return JSONResponse(
            status_code=403,
            content={"detail": "Operation not permitted"}
        )

    if request.method != "GET":
        return JSONResponse(
            status_code=405,
            content={"detail": "Method not permitted"}
        )

    if request.url.query:
        return JSONResponse(
            status_code=400,
            content={"detail": "Query parameters not permitted"}
        )

    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"

    return response


def execute_operation(operation):
    try:
        return operation()

    except NotFound:
        raise HTTPException(
            status_code=404,
            detail="Monitored container not found"
        )

    except PermissionError:
        raise HTTPException(
            status_code=403,
            detail="Container access denied"
        )

    except (DockerException, RequestException):
        raise HTTPException(
            status_code=503,
            detail="Docker API unavailable"
        )


@app.get("/state")
def get_state(request: Request):
    return execute_operation(
        request.app.state.gateway.get_state
    )


@app.get("/events")
def get_events(request: Request):
    return execute_operation(
        request.app.state.gateway.get_events
    )


@app.get("/logs")
def get_logs(request: Request):
    return execute_operation(
        request.app.state.gateway.get_logs
    )