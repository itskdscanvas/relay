# 3. Store telemetry in Postgres first

**Status:** accepted, December 2026

## Context

Events must be stored before the API answers, and the same event sent twice must be stored once. The volume isn't known yet.

## Decision

Insert events straight into Postgres, with `(owner_id, event_id)` as the primary key. Keep this behind the `EventSink` interface.

## Trade-off

There is nothing else to run, a 202 means the data is durable, and the database itself rules out duplicates. In return, ingestion shares its resources with sign-in, and every request waits for a commit.

Two parts of this will not survive a switch unchanged:

- **The `duplicates` count.** A queue doesn't know about duplicates when it accepts an event, so replacing the sink changes the API response.
- **The unique constraint.** Postgres requires the partition key in every unique constraint. Partitioning by `occurred_at` would mean `(owner_id, event_id, occurred_at)`, which only catches duplicates that carry the same time.

## Time to change when

- ingestion latency rises while the insert is the slowest part
- the events table outgrows memory, or deleting old rows takes too long
- ingestion load slows down sign-in
