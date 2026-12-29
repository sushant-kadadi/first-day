---
name: docker-compose
description: Local services via Docker Compose or dev containers (databases, queues, caches)
detect: docker-compose.yml, docker-compose.yaml, compose.yml, compose.yaml
---
# Docker Compose / dev services playbook

## Understand what the services are for
- Read the compose file: which services are *dependencies* (postgres, redis, kafka) and
  which is the *app*. Tests usually need only the dependencies.
- Note published ports and env files (`env_file: .env`). A missing `.env` with only a
  `.env.example` is a classic day-one trap; copying the example is a reasonable new-hire
  workaround, but log it as `missing_docs` if the docs don't say so.

## Inside the first-day sandbox
- The sandbox usually has no Docker daemon of its own. If `docker compose up` fails because
  there's no daemon, don't try to install one. Log `environment` friction that the tests
  need services and the docs offer no fallback (testcontainers, sqlite mode, mocks), then
  continue with whatever can run without them (unit tests, build).
- If the repo documents a no-services mode (`TEST_DB=sqlite`, `-short`, `--skip-integration`)
  use it, and say so in your summary.

## Friction worth logging
- Services required for *unit* tests (a sign the test split is missing).
- Health checks missing, so tests race the database start.
- Ports that clash with common local services (5432, 6379) with no override documented.

## Don't
- Don't run `docker system prune`, mount the host Docker socket, or start privileged
  containers.
