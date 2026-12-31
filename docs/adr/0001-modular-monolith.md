# 1. Start as a modular monolith

**Status:** accepted, December 2026

## Context

The product's main use case isn't decided. Features will be added, and some may later need to run on their own.

## Decision

Build one deployable app out of modules that only talk through each other's `public.py`. import-linter enforces this in `make check`.

## Trade-off

One process is simple to run, test and change, and a call between modules can't fail on the network. In return, all modules are deployed together, share one database server, and can slow each other down. The boundaries also cost some extra files and copying between layers.

## Time to change when

- one module needs very different scaling from the rest, such as ingestion slowing down sign-in
- teams regularly wait for each other to deploy
- a module needs a different database or runtime

Then split out that module, not all of them. [Splitting a module out](../architecture.md#splitting-a-module-out) lists the steps.
