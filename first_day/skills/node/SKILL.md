---
name: node
description: JavaScript/TypeScript projects (npm, pnpm, yarn, bun, workspaces)
detect: package.json, pnpm-lock.yaml, yarn.lock, package-lock.json, bun.lockb, .nvmrc
---
# Node onboarding playbook

## Find the intended toolchain first
- Node version: `.nvmrc`, `.node-version`, `package.json` `engines.node`, `volta` field, CI
  files. Compare with `node --version`; a mismatch is `environment` friction.
- Package manager: the lockfile decides. `pnpm-lock.yaml` → pnpm, `yarn.lock` → yarn,
  `bun.lockb` → bun, `package-lock.json` → npm. `packageManager` in `package.json` pins the
  exact version; use `corepack enable` if it names pnpm or yarn.

## Standard path
1. Install with the frozen lockfile: `npm ci`, `pnpm install --frozen-lockfile`,
   `yarn install --immutable` (berry) or `--frozen-lockfile` (classic).
2. Read `scripts` in `package.json` before guessing. Prefer the documented script; otherwise
   `build`, then `test`. Set `CI=true` so test runners don't enter watch mode.
3. Workspaces/monorepos (`workspaces`, `pnpm-workspace.yaml`, turbo, nx): run from the root
   unless the docs say otherwise.

## Friction worth logging
- A lockfile from a different package manager than the README tells you to use.
- `postinstall` scripts that download binaries or need network access the docs don't mention.
- Tests that start in watch mode and hang (needs `CI=true` or `--run`).
- Peer-dependency conflicts that need `--legacy-peer-deps`.

## Don't
- Don't delete the lockfile or run `npm install` to "fix" a frozen install; that changes the
  dependency tree a teammate would get. Log it instead.
