from fastapi import APIRouter, Request, Response
from prometheus_client import CollectorRegistry, Counter, Histogram, ProcessCollector
from prometheus_client.exposition import CONTENT_TYPE_LATEST, generate_latest

from relay.core.config import Settings
from relay.core.errors import Unauthenticated
from relay.core.security import matches

router = APIRouter(tags=["operations"])

# Clients can send any method name, and each new label value is a new time series.
KNOWN_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
LABELS = ("method", "route")


class Metrics:
    """Request metrics for this process. Each copy of the app is scraped separately."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        ProcessCollector(registry=self.registry)
        self._requests = Counter(
            "http_requests", "Requests handled.", (*LABELS, "status"), registry=self.registry
        )
        self._errors = Counter(
            "http_request_errors", "Responses with a 5xx status.", LABELS, registry=self.registry
        )
        self._latency = Histogram(
            "http_request_duration_seconds", "Time to respond.", LABELS, registry=self.registry
        )

    def observe(self, *, method: str, route: str, status: int, seconds: float) -> None:
        method = method if method in KNOWN_METHODS else "OTHER"
        self._requests.labels(method, route, str(status)).inc()
        self._latency.labels(method, route).observe(seconds)
        if status >= 500:
            self._errors.labels(method, route).inc()


@router.get("/metrics", include_in_schema=False)
async def metrics(request: Request) -> Response:
    """Open in development. Needs the METRICS_TOKEN bearer token whenever one is set."""
    settings: Settings = request.app.state.settings
    if settings.metrics_token is not None:
        expected = f"Bearer {settings.metrics_token.get_secret_value()}"
        if not matches(expected, request.headers.get("authorization", "")):
            raise Unauthenticated("A valid metrics token is required.")
    body = generate_latest(request.app.state.metrics.registry)
    return Response(body, headers={"Content-Type": CONTENT_TYPE_LATEST})
