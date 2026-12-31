# Architecture

Relay is a modular monolith: one process to run and deploy, with boundaries inside it that a tool enforces. [ADR 1](adr/0001-modular-monolith.md) explains why.

## Modules

```mermaid
flowchart TD
    main["main.py<br/>wiring only"]
    web["web<br/>pages, templates, static files"]
    subgraph telemetry
        tapi[api] --> tpublic[public] --> tservice[service] --> tsink[sink] --> trepo[repository] --> tmodels[models]
    end
    subgraph identity
        iapi[api] --> ipublic[public] --> iservice[service] --> irepo[repository] --> imodels[models]
    end
    core["core<br/>config, database, security, logging, errors, rate limits, metrics"]

    main --> web & tapi & iapi
    web --> tpublic & ipublic
    tapi --> ipublic
    telemetry --> core
    identity --> core
    web --> core
```

| File | Job | Must not |
|---|---|---|
| `api.py` | Parse input, call the service, shape the response | Contain business rules |
| `public.py` | The only file other modules and `web/` may import | Expose database models |
| `service.py` | Business rules | Import FastAPI or SQLAlchemy |
| `repository.py` | Every database query | Be used outside its module |
| `models.py` | Database tables | Appear in API responses |
| `schemas.py` | API input and output | Be used by the service |

`make check` runs import-linter, whose contracts in `pyproject.toml` fail the build when an import breaks these rules. Two things sit outside them on purpose: `main.py` imports each module's router, and `migrations/env.py` imports each module's models so that Alembic can see the tables.

Only the telemetry `EventSink` has an interface, because it is the one place where a second implementation is likely.

## The path of a request

Sending events with an ingest key:

```mermaid
sequenceDiagram
    participant C as Client
    participant M as Middleware
    participant A as telemetry/api
    participant S as telemetry/service
    participant R as Redis
    participant P as Postgres
    C->>M: POST /api/v1/telemetry/events
    M->>M: assign request ID, cap the body size
    M->>A: request
    A->>S: who owns this key?
    S->>P: look up the key's hash
    A->>A: validate the batch
    A->>S: ingest(owner, events)
    S->>R: count against the owner's limit
    S->>S: check times and properties
    S->>P: insert, skip known IDs, commit
    S-->>A: accepted and duplicate counts
    A-->>C: 202
    M->>M: record metrics and one log line
```

- **Errors.** Services raise the errors in `core/errors.py`, and `core/problems.py` turns them into one JSON shape. Outside `/api/`, browsers get an HTML page instead. Unexpected errors become a plain 500, with the details only in the log, under the same request ID.
- **Transactions.** A request gets one database session, and the service commits it. The commit happens before the response is built, never in a dependency's cleanup, so a 202 always means the events are stored.
- **Cookies and CSRF.** `current_session` refuses any request that could change state without the session's `X-CSRF-Token`, so an endpoint can't forget the check. The sign-in and registration forms use a token tied to a cookie of their own, because no session exists yet.

## Data ownership

Each table belongs to one module and carries its name as a prefix. A module never queries another module's tables.

`telemetry_events.owner_id` holds a user ID but has **no foreign key**. A foreign key would tie the two modules to one database. The cost is that nothing removes a user's events when the user is deleted: whoever builds account deletion has to call telemetry to do it.

## Adding a module

1. Create `src/relay/modules/<name>/` with `api.py`, `service.py`, `repository.py`, `models.py`, `schemas.py` and `public.py`. Leave out what you don't need.
2. Prefix its tables with the module name.
3. Import its models in `migrations/env.py` and generate a migration.
4. Include its router in `main.py`.
5. Add it to the contracts in `pyproject.toml`.
6. If it needs data from another module, call that module's `public.py`.

## Splitting a module out

Telemetry is the likely first candidate. Its code already depends on identity only through `current_session`, and its tables have no links to others.

1. Give the new service its own copy of `core/`, or publish `core/` as a package.
2. Move the two telemetry tables to their own database.
3. Replace `current_session` with a call to identity that checks a session.
4. Replace `telemetry/public.py` with an HTTP client that has the same functions, so `web/` doesn't change.

## Growing

These are expectations, not measurements. Load test before acting on them.

**At 10 times the traffic** the design stays the same.

- Run more copies of the app. They share nothing but Postgres and Redis.
- Add PgBouncer once the copies' connection pools get close to Postgres's limit.
- Move the summary to a rollup table if counting raw events becomes slow.
- Set a retention period for events.

**At 100 times the traffic** ingestion no longer fits in the same database as accounts.

- Put a queue behind `EventSink` and write to Postgres in larger batches. A queue can't report duplicates straight away, so the `duplicates` field would have to go.
- Partition events by time, which makes deleting old ones cheap. A unique constraint has to include the partition column, so removing duplicates would need another approach. See [ADR 3](adr/0003-telemetry-in-postgres.md).
- Consider a column store for summaries.
- Split telemetry into its own service, because it would then need to scale and fail separately from sign-in.
