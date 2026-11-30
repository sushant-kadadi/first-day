# Default sandbox for first-day: a "fresh laptop" with common toolchains,
# similar to what a new engineer would have after standard IT setup.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential ca-certificates curl git make pkg-config unzip xz-utils \
        python3 python3-pip python3-venv pipx \
        nodejs npm \
        golang-go \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf /usr/bin/python3 /usr/local/bin/python

WORKDIR /workspace
