---
name: rust
description: Rust crates and cargo workspaces (rustup toolchains, features, cargo test)
detect: Cargo.toml, Cargo.lock, rust-toolchain, rust-toolchain.toml
---
# Rust onboarding playbook

## Find the intended toolchain first
- `rust-toolchain.toml` / `rust-toolchain` pins the channel and components. If `cargo` is
  missing, the usual install is `curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y`
  then `. "$HOME/.cargo/env"` in the same command line. Log it as `environment` friction if
  the docs assume Rust is already installed.
- `rust-version` in `Cargo.toml` is the MSRV.

## Standard path
1. `cargo build` (workspace root builds all members).
2. `cargo test`; if the docs mention features, use them (`--all-features` or the listed set).
3. Native dependencies (`openssl-sys`, `libz-sys`, `bindgen`) need system packages; the
   build error names them.

## Friction worth logging
- Native system libraries not listed in the docs (`pkg-config`, `libssl-dev`, `clang`).
- Nightly-only features with no pinned toolchain.
- Very long first builds (log `slow_step` with the time) with no mention of `sccache` or a
  build cache.

## Don't
- Don't edit `Cargo.toml` features or versions to get a build through.
