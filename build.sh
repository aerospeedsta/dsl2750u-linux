#!/usr/bin/env bash
# Unified top-level build entry point for D-Link DSL-2750U (RTL8676S / RLX5281) Linux 7.3.6 firmware.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export ROOT_DIR
export VERSION="${VERSION:-v24.5}"
export JOBS="${JOBS:-$(nproc)}"
export BUILD_DIR="${BUILD_DIR:-$ROOT_DIR/build}"
export DL_DIR="${DL_DIR:-$ROOT_DIR/downloads}"
export TOOLCHAIN_DIR="${TOOLCHAIN_DIR:-$ROOT_DIR/toolchain}"

usage() {
  cat <<EOF
Usage: ./build.sh [options]

Stages (default: --all):
  --all           Run toolchain (if missing), userspace, kernel, and pack stages
  --toolchain     Build strict MIPS-I soft-float GCC + musl via musl-cross-make
  --userspace     Download & build static MIPS-I userspace + firmware blobs
  --kernel        Download Linux 7.3.6, apply patches, build vmlinux + .ko modules + ISA audit
  --pack          Assemble rootfs SquashFS, pack TBS .img, verify LZMA & SHA-256
  --clean         Remove build/ staging directory (keeps downloads/ and toolchain/)

Environment overrides:
  VERSION=v24.5                 Output image tag (build/dsl2750u-linux7.3.6-\$VERSION.img)
  CROSS_COMPILE=...             Reuse an existing MIPS-I cross-compiler prefix (skips toolchain build)
  MUSL_CC=...                   Reuse an existing MIPS-I musl-gcc wrapper
  JOBS=N                        Parallel build jobs (default: nproc)
EOF
}

run_tc=0 run_us=0 run_kn=0 run_pk=0
if [ "$#" -eq 0 ]; then
  run_tc=1; run_us=1; run_kn=1; run_pk=1
else
  for arg in "$@"; do
    case "$arg" in
      --all)       run_tc=1; run_us=1; run_kn=1; run_pk=1 ;;
      --toolchain) run_tc=1 ;;
      --userspace) run_us=1 ;;
      --kernel)    run_kn=1 ;;
      --pack)      run_pk=1 ;;
      --clean)     rm -rf "$BUILD_DIR"; echo "Cleaned $BUILD_DIR"; exit 0 ;;
      -h|--help)   usage; exit 0 ;;
      *)           echo "Unknown option: $arg" >&2; usage; exit 1 ;;
    esac
  done
fi

mkdir -p "$BUILD_DIR" "$DL_DIR"

[ "$run_tc" = 1 ] && "$ROOT_DIR/scripts/01-build-toolchain.sh"
[ "$run_us" = 1 ] && "$ROOT_DIR/scripts/02-build-userspace.sh"
[ "$run_kn" = 1 ] && "$ROOT_DIR/scripts/03-build-kernel.sh"
[ "$run_pk" = 1 ] && "$ROOT_DIR/scripts/04-pack-image.sh"

echo "=== BUILD COMPLETE ==="
