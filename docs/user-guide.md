# User guide

For people with a Relay account. If you run Relay for others, see the [admin guide](admin-guide.md).

Relay counts events: things that happen in your website, app or scripts, such as a page view or a sign-up. The website shows your account and today's total. Sending events, reading them back and managing keys is done through the API, because there are no pages for that yet.

- [Your account](#your-account)
- [The Overview page](#the-overview-page)
- [Messages you may see](#messages-you-may-see)
- [Sending events](#sending-events)
- [Reading your events](#reading-your-events)
- [Managing keys](#managing-keys)

The examples use `http://localhost:8000`. Replace it with the address your admin gave you.

## Your account

### Create one

1. Open Relay and choose **Create an account** at the top right.
2. Enter your email address, then a password twice.
3. Choose **Create account**. You are signed in straight away.

![The registration page with an email address filled in](images/register.png)

The password needs 12 to 128 characters. Nothing else is required, so a few random words work well. A password manager can fill in the form.

If something is wrong, the message appears under the field. Your email stays filled in, but you have to type the passwords again.

![The registration page saying to use at least 12 characters](images/register-error.png)

### Sign in

Enter your email and password at `/login`. Capital letters in the email don't matter.

![The sign-in page](images/login.png)

You stay signed in for 14 days in that browser, even if you close it. Your admin can change this period. Each browser or device signs in separately.

### Sign out

Choose **Sign out** at the top right. This ends the session in that browser only. Others stay signed in.

### What you can't do yourself yet

Ask your admin if you want to:

- reset a forgotten password or change your current one
- sign out everywhere, for example after losing a device
- delete your account

There is no way to change your email address yet.

## The Overview page

![The Overview page, showing the signed-in email and 100 events](images/overview.png)

After signing in you see which account you are using and how many events it recorded in the last 24 hours. The number counts when the events happened, not when they arrived. Reload the page to update it.

You only ever see your own events.

## Messages you may see

| Message | What to do |
|---|---|
| Email or password is incorrect. | Check both. Relay doesn't say which one is wrong, to protect your account. |
| An account with this email already exists. | Sign in instead. |
| Too many attempts. Try again in … | Wait for the time shown. A correct password won't work before then. If you weren't the one trying, tell your admin. |
| This page expired before you sent it. | Send the form again. If it keeps happening, allow cookies for this site. |
| That didn't go through | Go back, reload the page and try again. |
| Something went wrong | Try again shortly. If it continues, send your admin the **Request ID** from the page. |

## Sending events

This part needs a terminal with `curl`, `jq` and `uuidgen`.

### 1. Sign in from the terminal

```sh
RELAY=http://localhost:8000
JAR=$(mktemp)
echo "Email:";    read -r EMAIL
echo "Password:"; read -rs PASSWORD

CSRF=$(jq -n --arg email "$EMAIL" --arg password "$PASSWORD" '{$email, $password}' \
  | curl -s -c "$JAR" -H 'Content-Type: application/json' -d @- $RELAY/api/v1/auth/login \
  | jq -r .csrf_token)
```

`JAR` is a temporary file holding your session. `CSRF` is a second code that Relay asks for whenever you change something. Keep this terminal open for the next steps.

### 2. Create an ingest key

An ingest key lets a program send events to your account without your password. It can't read events or change anything.

```sh
KEY=$(curl -s -b "$JAR" -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  -d '{"name": "website"}' $RELAY/api/v1/telemetry/keys | jq -r .key)
echo "$KEY"
```

**Save the key now.** Relay stores only a fingerprint of it and can't show it again. Treat it like a password, and create one per program so that you can revoke them separately.

### 3. Send an event

```sh
curl -s -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  $RELAY/api/v1/telemetry/events -d '{
  "events": [{
    "event_id": "'$(uuidgen)'",
    "name": "page.viewed",
    "occurred_at": "'$(date -u +%FT%TZ)'",
    "source": "website",
    "schema_version": 1,
    "properties": {"path": "/pricing"}
  }]
}'
```

Relay answers `{"accepted":1,"duplicates":0}`, and the number on the Overview page goes up.

The same from Python, without extra packages:

```python
import json, os, urllib.request, uuid
from datetime import UTC, datetime

event = {
    "event_id": str(uuid.uuid4()),
    "name": "signup.completed",
    "occurred_at": datetime.now(UTC).isoformat(),
    "source": "backend",
    "schema_version": 1,
    "properties": {"plan": "free"},
}
request = urllib.request.Request(
    os.environ["RELAY"] + "/api/v1/telemetry/events",
    data=json.dumps({"events": [event]}).encode(),
    headers={
        "Authorization": "Bearer " + os.environ["KEY"],
        "Content-Type": "application/json",
    },
)
print(urllib.request.urlopen(request).read().decode())
```

Run `export RELAY KEY` first, so that Python can see both values.

### What goes into an event

| Field | Rules |
|---|---|
| `event_id` | A UUID you create. It is how Relay recognises an event sent twice. |
| `name` | What happened. Up to 100 letters, digits and `_ . : / -`, with no spaces. |
| `occurred_at` | When it happened, with a time zone. At most 5 minutes in the future. |
| `source` | Where it came from. Same rules as `name`. |
| `schema_version` | A number from 1 to 32767. Raise it when you change what `properties` contains. |
| `properties` | Optional details as a JSON object, up to 8 KB. Leave out passwords and personal data you don't need. |

One request can carry 1 to 100 events and up to 1 MB.

### When sending fails

| Answer | Meaning | What to do |
|---|---|---|
| 202 | Stored safely | Nothing |
| 401 | The key is wrong or revoked | Check the key, or create a new one |
| 413 | The request is too large | Send fewer events at once |
| 422 | Something in the batch is invalid, so **none of it was stored** | Fix the fields listed under `errors` and send the batch again |
| 429 | Too many requests | Wait for the number of seconds in the `Retry-After` header |
| 500 or no answer | A problem on the server or the network | Send the same batch again |

Sending a batch again is always safe if you keep the same `event_id` values: whatever is already stored counts as a duplicate and isn't stored twice.

## Reading your events

These need the terminal session from step 1.

The latest events:

```sh
curl -s -b "$JAR" "$RELAY/api/v1/telemetry/events?limit=10" | jq
```

Only one name, from a certain time on:

```sh
curl -s -b "$JAR" "$RELAY/api/v1/telemetry/events?name=page.viewed&start=2026-12-01T00:00:00Z" | jq
```

Totals by name and day for December:

```sh
curl -s -b "$JAR" "$RELAY/api/v1/telemetry/summary?bucket=day&start=2026-12-01T00:00:00Z&end=2027-01-01T00:00:00Z" | jq
```

- `start` is included and `end` is not. Write times with a `Z` for UTC.
- A list holds up to 100 events. If `next_cursor` isn't `null`, add `&cursor=` and its value to get the next page.
- A summary covers the last 24 hours by hour unless you say otherwise. Days start at midnight UTC. The longest range is 31 days by hour or 366 days by day.

## Managing keys

These also need the terminal session from step 1.

List your keys. Only the first characters of each are shown:

```sh
curl -s -b "$JAR" $RELAY/api/v1/telemetry/keys | jq
```

Revoke one, using its `id` from the list:

```sh
curl -s -b "$JAR" -X DELETE -H "X-CSRF-Token: $CSRF" $RELAY/api/v1/telemetry/keys/PASTE-THE-ID
```

A revoked key stops working at once and can't be restored. To replace a key, create the new one, switch your program over, then revoke the old one.

When you are done, sign the terminal out:

```sh
curl -s -b "$JAR" -X POST -H "X-CSRF-Token: $CSRF" $RELAY/api/v1/auth/logout; rm "$JAR"
```
