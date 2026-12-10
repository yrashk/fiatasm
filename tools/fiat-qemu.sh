#!/bin/sh
# Select and launch a backend for the static Fiat REPL guests.
set -eu

system=$(uname -s)
directory=$(dirname "$0")
image=${FIAT_QEMU_IMAGE:-fiat-repl-qemu:local}
docker_status=unchecked

check_docker() {
    [ "$docker_status" = unchecked ] || return 0
    if ! command -v docker > /dev/null 2>&1; then
        docker_status='Docker is not installed'
    elif ! docker image inspect "$image" > /dev/null 2>&1; then
        docker_status="Docker image $image is inaccessible (run make repl-qemu-image)"
    else
        docker_status=ready
    fi
}

select_backend() {
    isa=$1
    case "$isa" in
        arm64) emulator=qemu-aarch64; target=a64 ;;
        x86-64) emulator=qemu-x86_64; target=x64 ;;
        rv64) emulator=qemu-riscv64; target=rv64 ;;
        *) description="unknown guest ISA $isa"; return 1 ;;
    esac
    guest=${2:-$directory/fiat-repl-linux-$target}
    if [ ! -f "$guest" ] || [ ! -x "$guest" ]; then
        description='guest executable missing (run make repl-guests)'
        return 1
    fi

    if [ -n "${FIAT_QEMU:-}" ]; then
        if ! command -v "$FIAT_QEMU" > /dev/null 2>&1; then
            description="FIAT_QEMU executable $FIAT_QEMU is unavailable"
            return 1
        fi
        backend=override
        description="FIAT_QEMU (${FIAT_QEMU##*/})"
        return 0
    fi

    case "$system" in
        Linux)
            if ! command -v "$emulator" > /dev/null 2>&1; then
                emulator=$emulator-static
                if ! command -v "$emulator" > /dev/null 2>&1; then
                    description="install ${emulator%-static} or $emulator"
                    return 1
                fi
            fi
            backend=user
            description="$emulator (QEMU user mode)"
            ;;
        Darwin)
            if [ "$isa" = x86-64 ] && [ "${FIAT_QEMU_BACKEND:-}" != docker ] &&
                command -v blink > /dev/null 2>&1 && blink -v > /dev/null 2>&1; then
                backend=blink
                description='Blink'
                return 0
            fi
            check_docker
            if [ "$docker_status" != ready ]; then
                description=$docker_status
                if [ "$isa" = x86-64 ] && [ "${FIAT_QEMU_BACKEND:-}" != docker ]; then
                    description="Blink unavailable ($docker_status)"
                fi
                return 1
            fi
            backend=docker
            description="Docker ($emulator)"
            ;;
        *)
            description="unsupported host $system"
            return 1
            ;;
    esac
}

if [ "${1:-}" = --status ]; then
    printf '  QEMU guests\n'
    for guest_isa in arm64 x86-64 rv64; do
        if select_backend "$guest_isa"; then
            printf '    %-7s  %s\n' "$guest_isa" "$description"
        else
            printf '    %-7s  unavailable (%s)\n' "$guest_isa" "$description"
        fi
    done
    exit 0
fi

if ! select_backend "${1:?missing ISA}" "${2:?missing guest executable}"; then
    printf 'QEMU guest unavailable (%s).\n' "$description" >&2
    exit 2
fi

case "$backend" in
    override) FIAT_REPL_QEMU=1 exec "$FIAT_QEMU" "$guest" ;;
    user) FIAT_REPL_QEMU=1 exec "$emulator" "$guest" ;;
    blink)
        # The VFS build needs a writable guest root. Interpret with separate
        # 4 KiB guest pages for the REPL's protection changes and forked cells.
        root=$(mktemp -d)
        trap 'rm -rf "$root"' EXIT
        cp "$guest" "$root/fiat"
        BLINK_PREFIX="$root" FIAT_REPL_QEMU=1 blink -jm -L /dev/null /fiat
        ;;
    docker)
        directory=$(CDPATH='' cd "$(dirname "$guest")" && pwd -P)
        name=$(basename "$guest")
        set -- --rm -i
        if [ -t 0 ] && [ -t 1 ]; then
            set -- "$@" -t
        fi
        exec docker run "$@" --env FIAT_REPL_QEMU=1 --env TERM --env COLORTERM --env NO_COLOR \
            --mount "type=bind,source=$directory,target=/fiat,readonly" \
            "$image" "$emulator" "/fiat/$name"
        ;;
esac
