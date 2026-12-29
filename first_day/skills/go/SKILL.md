---
name: go
description: Go modules and workspaces (go build, go test, go generate, Makefiles around them)
detect: go.mod, go.work
---
# Go onboarding playbook

## Find the intended toolchain first
- `go.mod` has a `go` directive and possibly a `toolchain` line. With Go 1.21+ the toolchain
  may auto-download; if the sandbox blocks that, log `environment` friction.
- Generated code: look for `//go:generate` lines, `buf.gen.yaml`, `sqlc.yaml`, or a
  `generate` target in a Makefile. Missing generated files are the most common Go
  onboarding failure.

## Standard path
1. `go mod download`
2. The documented build; otherwise `go build ./...`
3. The documented tests; otherwise `go test ./...` (add `-short` if the docs mention
   integration tests that need services).
4. If there's a Makefile, read it: `make test` often sets build tags or env vars that a
   plain `go test` misses.

## Friction worth logging
- Build tags required for tests (`-tags integration`) that aren't documented.
- Private modules (`GOPRIVATE`) needing credentials a new hire won't have.
- Tools pinned in `tools.go` that must be installed with `go install` first.

## Don't
- Don't run `go mod tidy` and continue with the modified `go.mod`; if tidy is needed, the
  repo is out of sync. Log it as `build_failure` with the diff it would make.
