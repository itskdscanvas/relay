"""Everything other modules and the web layer may use from telemetry."""

from typing import Annotated

from fastapi import Depends, Request

from relay.core.db import DbSession
from relay.modules.telemetry.repository import TelemetryRepository
from relay.modules.telemetry.service import TelemetryService
from relay.modules.telemetry.sink import PostgresEventSink

__all__ = ["Telemetry", "TelemetryService"]


def _telemetry(request: Request, db: DbSession) -> TelemetryService:
    state = request.app.state
    repository = TelemetryRepository(db)
    return TelemetryService(
        repository, PostgresEventSink(repository), state.limiter, state.settings
    )


Telemetry = Annotated[TelemetryService, Depends(_telemetry)]
