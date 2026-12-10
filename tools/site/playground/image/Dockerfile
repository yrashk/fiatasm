# syntax=docker/dockerfile:1
# Base image for fiatasm.org/try/ (linux/arm64 Debian 13 + Fiat toolchain runtime).
FROM scratch
LABEL org.opencontainers.image.source="https://github.com/yrashk/fiatasm"
LABEL org.opencontainers.image.description="Base rootfs for fiatasm.org/try/ unkernel playground"

ADD debian-rootfs.tar.gz /
COPY packages unkernel-packages setup-base check-editors /tmp/fiat-base/
COPY rootfs/ /
RUN /tmp/fiat-base/setup-base && rm -rf /tmp/fiat-base
