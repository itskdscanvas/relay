# Relay

A Python backend to build a product on: accounts, server-side sessions, sign-in pages and a small telemetry API. It is one deployable app with strict internal boundaries, so a feature can be added, or a module split out, without rewriting the rest.

Built with FastAPI, PostgreSQL, SQLAlchemy, Redis and Jinja2. [docs/architecture.md](docs/architecture.md) explains how it fits together.

## Run it

You need Docker with Compose, and `make`.

```sh
git clone <repository-url> relay && cd relay
cp .env.example .env
make up
```

Open <http://localhost:8000> and create an account. The API docs are at <http://localhost:8000/api/docs>.

`make down` stops everything and keeps the data.

## Guides

- [User guide](docs/user-guide.md): accounts, the pages, sending and reading events
- [Admin guide](docs/admin-guide.md): accounts, backups, logs and running it in production

## Develop

You also need [uv](https://docs.astral.sh/uv/), which installs the right Python by itself.

```sh
make setup
make check
```

`make setup` installs the dependencies. `make check` runs formatting, lint, types, import boundaries and tests. It starts Postgres and Redis in Docker and tests against them. To run the app on the host instead of in Docker, use `make services migrate run`. Run `make` to see every command.

To create a migration after changing a model:

```sh
uv run --env-file .env alembic revision --autogenerate -m "describe the change"
```

## Try the API

These need `jq` and `uuidgen`. In zsh, run `setopt interactivecomments` first, so that it accepts the comments.

```sh
API=http://localhost:8000/api/v1
JAR=$(mktemp)

# Register. The session goes into the cookie jar, the CSRF token into a variable.
CSRF=$(curl -s -c "$JAR" -H 'Content-Type: application/json' $API/auth/register \
  -d '{"email":"ada@example.com","password":"correct horse battery","password_confirmation":"correct horse battery"}' \
  | jq -r .csrf_token)

# Create an ingest key. This is the only time it is shown.
KEY=$(curl -s -b "$JAR" -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  $API/telemetry/keys -d '{"name":"demo"}' | jq -r .key)

# Send an event with the key. Sending it again counts as a duplicate.
curl -s -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' $API/telemetry/events -d '{
  "events": [{
    "event_id": "'$(uuidgen)'", "name": "page.viewed", "occurred_at": "'$(date -u +%FT%TZ)'",
    "source": "web", "schema_version": 1, "properties": {"path": "/pricing"}
  }]
}'

# Read it back, then sign out.
curl -s -b "$JAR" "$API/telemetry/events?limit=10"
curl -s -b "$JAR" "$API/telemetry/summary?bucket=hour"
curl -s -b "$JAR" -X POST -H "X-CSRF-Token: $CSRF" $API/auth/logout
```

If you signed in earlier, `GET /auth/me` returns the CSRF token again.

## Settings

Every setting is an environment variable, read by `src/relay/core/config.py`. `.env.example` explains the ones you are likely to change.

| Variable | Default | Purpose |
|---|---|---|
| `APP_NAME` | `Relay` | Product name in pages and API docs |
| `ENVIRONMENT` | `development` | `development`, `test` or `production` |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `HOST`, `PORT` | `127.0.0.1`, `8000` | Where the server listens |
| `SECRET_KEY` | development only | Signs CSRF tokens |
| `DATABASE_URL` | local Postgres | Must use the `postgresql+asyncpg` driver |
| `DATABASE_POOL_SIZE` | `10` | Connections per copy of the app |
| `REDIS_URL` | local Redis | Shared rate limit counters |
| `METRICS_TOKEN` | none | Bearer token for `/metrics` |
| `TRUSTED_PROXIES` | none | Networks whose `X-Forwarded-For` is believed |
| `SESSION_LIFETIME_DAYS` | `14` | Sessions end this long after login |
| `MAX_BODY_BYTES` | `1048576` | Largest request body |
| `MAX_EVENT_PROPERTIES_BYTES` | `8192` | Largest `properties` object of one event |
| `LOGIN_ATTEMPTS_PER_IP_PER_MINUTE` | `20` | |
| `LOGIN_ATTEMPTS_PER_ACCOUNT_PER_QUARTER_HOUR` | `10` | |
| `REGISTRATIONS_PER_IP_PER_HOUR` | `20` | |
| `INGEST_REQUESTS_PER_OWNER_PER_MINUTE` | `600` | |

### In production

With `ENVIRONMENT=production` the app refuses to start unless `SECRET_KEY` and `METRICS_TOKEN` have at least 32 characters and `DATABASE_URL` has a password that isn't the default. Cookies become `Secure`, and the API docs are switched off.

- Terminate TLS in a proxy that passes the original `Host` header, and put the proxy's network in `TRUSTED_PROXIES`. Without that, every visitor shares one rate limit.
- Run `alembic upgrade head` as its own step before starting new copies. The app never migrates itself.
- `compose.yaml` is for local development. Its database password is public.

## Choices worth knowing

- **Registering signs you in.** It also reveals whether an email already has an account. Hiding that needs email verification, so for now rate limiting is the only protection.
- **Sessions have a fixed lifetime** and don't extend while in use.
- **Anyone can use up an account's login attempts**, which locks its owner out of signing in for up to 15 minutes. Existing sessions keep working.
- **Without Redis, each copy counts rate limits on its own**, so limits get looser but never disappear.
- **One invalid event refuses its whole batch.** Fix it and send the batch again: events already stored count as duplicates.
- **Times are UTC.** Filters, summaries and the 24-hour count use `occurred_at`, which may be at most 5 minutes in the future.
- **Summaries** cover at most 31 days by hour or 366 days by day, and stop at 10,000 rows with `truncated: true`.
- **PostgreSQL 18, not 19.** Version 19 had no point release yet when this was built.

## Next steps

Not built yet, on purpose:

- Email verification and password reset
- Social login
- Roles and teams
- Deleting an account, which also has to delete its telemetry (see [architecture](docs/architecture.md#data-ownership))
- A retention period for events, and a job that removes old sessions

## Licence of the fonts

Geist and Geist Mono are included under the [SIL Open Font License](src/relay/web/static/fonts/OFL.txt).
