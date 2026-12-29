---
name: bazel
description: Bazel/Bazelisk monorepos (MODULE.bazel, WORKSPACE, .bazelrc configs, bazel test)
detect: MODULE.bazel, WORKSPACE, WORKSPACE.bazel, .bazelversion, BUILD.bazel
---
# Bazel onboarding playbook

## Find the intended toolchain first
- `.bazelversion` pins Bazel. The expected launcher is Bazelisk (`bazel` on PATH resolves the
  pinned version). If neither is installed, install Bazelisk from its GitHub releases page
  and log `environment` friction if the docs don't say how.
- Read `.bazelrc` before building: `build:ci`, `test:ci`, remote cache and `--config` names
  are how the team actually runs things. Docs that say `bazel test //...` while CI uses
  `--config=ci` are worth a `wrong_docs` note if the plain command fails.
- Bzlmod (`MODULE.bazel`) vs `WORKSPACE`: both may exist during a migration; note which one
  the build actually uses.

## Standard path
1. `bazel version` (confirms the launcher and pinned version).
2. Build a narrow target first, e.g. the one in the README, before `//...`. First builds
   download toolchains and can take many minutes; use a long timeout.
3. `bazel test //...` or the documented target set. Use `--test_output=errors` so failures
   show their log.

## Friction worth logging
- Remote cache or remote execution flags that need credentials a new hire won't have
  (look for `--remote_cache`, `--bes_backend`, `--google_credentials`).
- Hermeticity leaks: a build that needs a host tool not declared as a toolchain
  (e.g. system `python3`, `protoc`, a specific `clang`).
- First build time (log `slow_step` with minutes) and whether a disk cache is configured.

## Don't
- Don't add `--noenable_bzlmod`, change `.bazelversion`, or edit BUILD files to get through.
