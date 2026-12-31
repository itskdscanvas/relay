# Admin guide

For whoever runs Relay. Using the website and sending events is covered in the [user guide](user-guide.md).

**Relay has no admin account and no admin pages.** Every account is an ordinary one. Being the admin means having access to the server, and you do the work with the commands below.

- [Start, stop and check](#start-stop-and-check)
- [Settings](#settings)
- [Looking after accounts](#looking-after-accounts)
- [Looking after data](#looking-after-data)
- [Logs and metrics](#logs-and-metrics)
- [Running it in production](#running-it-in-production)
- [When something is wrong](#when-something-is-wrong)

Run the commands in the project folder. They are written for the Docker setup that `make up` starts.

## Start, stop and check

| Task | Command |
|---|---|
| Start, or apply a new version | `make up` |
| Stop, keeping all data | `make down` |
| See what is running | `docker compose ps` |
| Check its health | `curl -s localhost:8000/readyz` |

`make up` also updates the database tables. `readyz` answers in one of three ways:

| `status` | Meaning |
|---|---|
| `ok` | Everything works |
| `degraded` | Redis is down. The site works, but rate limits are looser. |
| `unavailable` | Postgres is down. Nobody can sign in, and events are refused. |

> `docker compose down -v` deletes the database. `make down` doesn't.

## Settings

Edit `.env`, then run `make up`. The [README](../README.md#settings) lists every setting. These are the ones you are most likely to want:

| To | Change |
|---|---|
| Rename the product | `APP_NAME` |
| Keep people signed in for longer or shorter | `SESSION_LIFETIME_DAYS`. Applies from their next sign-in. |
| Allow more sign-in attempts | `LOGIN_ATTEMPTS_PER_…` |
| Allow more events | `INGEST_REQUESTS_PER_OWNER_PER_MINUTE` |

Anyone who can reach the site can create an account. Relay has no setting to close registration, so restrict access in front of it if that matters.

## Looking after accounts

These tasks change the database directly. Take a [backup](#back-up-and-restore) first, and open a database prompt:

```sh
docker compose exec postgres psql -U relay
```

Paste the blocks below into it, with the person's email address in lower case. Type `\q` to leave.

If an `UPDATE` or `DELETE` on `identity_users` answers with `0`, the email doesn't match any account.

### See all accounts

```sql
SELECT u.email, u.created_at::date AS joined, count(e.event_id) AS events
FROM identity_users u LEFT JOIN telemetry_events e ON e.owner_id = u.id
GROUP BY u.id ORDER BY u.created_at DESC;
```

### Reset a password

First make sure the request really comes from the account's owner. Then create a hash of the new password in a normal terminal. It asks for the password without showing it:

```sh
docker compose exec app python -c "from getpass import getpass; from argon2 import PasswordHasher; print(PasswordHasher().hash(getpass()))"
```

Use at least 12 characters, because nothing checks the length here. Then, at the database prompt, store the hash and end every session the person has:

```sql
\set email 'ada@example.com'
\set hash 'PASTE-THE-HASH'
BEGIN;
UPDATE identity_users SET password_hash = :'hash' WHERE email = :'email';
UPDATE identity_sessions SET revoked_at = now()
WHERE revoked_at IS NULL AND user_id = (SELECT id FROM identity_users WHERE email = :'email');
COMMIT;
```

You now know the password, and the person can't change it themselves yet. Choose one that is used nowhere else.

### Sign someone out everywhere

For a lost device or a suspected break-in. It works from the next click:

```sql
\set email 'ada@example.com'
UPDATE identity_sessions SET revoked_at = now()
WHERE revoked_at IS NULL AND user_id = (SELECT id FROM identity_users WHERE email = :'email');
```

After a break-in, also reset the password and revoke the ingest keys, which keep working otherwise:

```sql
UPDATE telemetry_ingest_keys SET revoked_at = now()
WHERE revoked_at IS NULL AND owner_id = (SELECT id FROM identity_users WHERE email = :'email');
```

### Let someone try again after too many attempts

The block ends by itself within 15 minutes for sign-ins, or an hour for registrations. To lift every limit now:

```sh
docker compose exec redis redis-cli FLUSHDB
```

This is safe, because Redis holds nothing but these counters.

### Delete an account and its data

This can't be undone. Delete the events and keys before the user, as shown, because the database doesn't remove them for you:

```sql
\set email 'ada@example.com'
BEGIN;
DELETE FROM telemetry_events WHERE owner_id = (SELECT id FROM identity_users WHERE email = :'email');
DELETE FROM telemetry_ingest_keys WHERE owner_id = (SELECT id FROM identity_users WHERE email = :'email');
DELETE FROM identity_users WHERE email = :'email';
COMMIT;
```

Check the numbers before the last line. `ROLLBACK;` instead of `COMMIT;` undoes everything. Backups still contain the account until you delete them.

## Looking after data

### Back up and restore

```sh
docker compose exec -T postgres pg_dump -U relay -Fc relay > relay-$(date +%F).dump
```

The file contains email addresses, password hashes and all events, so store it safely and outside the project folder. Nothing makes backups automatically.

Restoring **replaces everything** currently in the database:

```sh
docker compose stop app
docker compose exec -T postgres pg_restore -U relay -d relay --clean --if-exists --exit-on-error < relay-2026-12-31.dump
make up
```

Sessions and keys that were revoked after the backup work again. Revoke them once more if that matters.

### Remove old data

Relay keeps events forever. To delete those older than 90 days, along with finished sessions, run this at the database prompt:

```sql
DELETE FROM telemetry_events WHERE occurred_at < now() - interval '90 days';
DELETE FROM identity_sessions WHERE expires_at < now() OR revoked_at < now() - interval '30 days';
```

## Logs and metrics

Follow the log, or find everything about one request:

```sh
docker compose logs -f app
```

```sh
docker compose logs app | grep PASTE-REQUEST-ID
```

Each line is JSON. Users see the request ID on error pages, and API answers carry it in the `X-Request-ID` header. Useful events to look for:

| `event` | Meaning |
|---|---|
| `request` | One handled request, with its status and duration |
| `request_failed` | An unexpected error, with where it happened |
| `dependency_unreachable` | A health check couldn't reach Postgres or Redis |
| `rate_limiter_using_local_counts` | Redis is down and each copy counts on its own |

Passwords, tokens, keys and event contents are never logged.

`/metrics` serves Prometheus metrics. The most useful are `http_requests_total`, `http_request_errors_total` and `http_request_duration_seconds`. With `METRICS_TOKEN` set, Prometheus needs:

```yaml
scrape_configs:
  - job_name: relay
    authorization:
      credentials: YOUR-METRICS-TOKEN
    static_configs:
      - targets: ["relay-app:8000"]
```

## Running it in production

`make up` is for local use: its database password is public and it has no HTTPS. For real users you need your own Postgres and Redis, and a proxy that handles HTTPS.

**1. Write the settings** to a file such as `production.env`, and keep it out of git:

```
ENVIRONMENT=production
HOST=0.0.0.0
SECRET_KEY=FIRST-SECRET
METRICS_TOKEN=SECOND-SECRET
DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@DATABASE-HOST:5432/relay
REDIS_URL=redis://REDIS-HOST:6379/0
TRUSTED_PROXIES=172.18.0.0/16
```

- Create the two secrets by running `openssl rand -hex 32` twice.
- Characters such as `@`, `/` or `%` in the database password must be percent-encoded.
- `TRUSTED_PROXIES` is the network your proxy connects from.

Relay refuses to start with missing, short or default secrets, and says which one is wrong.

**2. Build the image, update the database, then start the app.** Run the middle command once per release, before starting new copies:

```sh
docker build -t relay-app .
docker run --rm --network YOUR-NETWORK --env-file production.env relay-app alembic upgrade head
docker run -d --name relay-app --restart unless-stopped --network YOUR-NETWORK --env-file production.env relay-app
```

**3. Put an HTTPS proxy in front.** With [Caddy](https://caddyserver.com), which gets certificates by itself, this is the whole configuration:

```
relay.example.com {
	respond /metrics 404
	reverse_proxy relay-app:8000
}
```

Any proxy works if it passes on the original `Host` header and sets `X-Forwarded-For`. HTTPS is required, because browsers drop the production cookies without it.

**4. Check it.** `https://relay.example.com/readyz` should say `ok`, and `/metrics` and `/api/docs` should both answer 404.

You can start several copies behind the proxy. They share nothing but Postgres and Redis.

If `SECRET_KEY` leaks, replace it and restart. Nobody is signed out, but pages that are already open need a reload.

## When something is wrong

| What you see | Likely cause |
|---|---|
| `permission denied` when running Docker | Your user isn't in the `docker` group, or you haven't logged out and in since joining it |
| `port is already allocated` | Something else uses port 8000, 5432 or 6379. Stop it, or change the middle number of that entry in `compose.yaml`. |
| The app stops at once in production | A setting was refused. The last log lines name it. |
| Every sign-in says "This page expired" | Production mode without HTTPS, so browsers drop the cookies |
| Everyone is told "Too many attempts" at once | `TRUSTED_PROXIES` is missing or wrong, so all visitors look like one |
| The API answers "Cross-site requests are not allowed" | The proxy replaces the `Host` header |
| Error 500 when signing in after an update | The database wasn't updated. Run `make up`, or step 2 above in production. |
