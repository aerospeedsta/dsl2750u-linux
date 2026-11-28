#!/usr/bin/env bash
# Stage 1: Build strict MIPS-I big-endian soft-float GCC + musl toolchain via musl-cross-make.
# Skipped automatically if CROSS_COMPILE is already set or toolchain/bin/mips-linux-muslsf-gcc exists.
set -euo pipefail

ROOT_DIR="${ROOT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
TOOLCHAIN_DIR="${TOOLCHAIN_DIR:-$ROOT_DIR/toolchain}"
BUILD_DIR="${BUILD_DIR:-$ROOT_DIR/build}"
JOBS="${JOBS:-$(nproc)}"

if [ -n "${CROSS_COMPILE:-}" ] && command -v "${CROSS_COMPILE}gcc" >/dev/null 2>&1; then
  echo "[toolchain] Reusing provided CROSS_COMPILE=${CROSS_COMPILE}"
  exit 0
fi

if [ -x "$TOOLCHAIN_DIR/bin/mips-linux-muslsf-gcc" ]; then
  echo "[toolchain] Already built at $TOOLCHAIN_DIR/bin/mips-linux-muslsf-gcc"
  exit 0
fi

echo "[toolchain] Building strict MIPS-I soft-float GCC + musl in $TOOLCHAIN_DIR ..."
MCM_DIR="$BUILD_DIR/musl-cross-make"
if [ ! -d "$MCM_DIR" ]; then
  git clone --depth=1 https://github.com/richfelker/musl-cross-make.git "$MCM_DIR"
fi

cat > "$MCM_DIR/config.mak" <<EOF
TARGET = mips-linux-muslsf
OUTPUT = $TOOLCHAIN_DIR
GCC_VER = 14.3.0
BINUTILS_VER = 2.44
MUSL_VER = 1.2.5
GCC_CONFIG += --with-arch=mips1 --with-abi=32 --with-float=soft --disable-nls
COMMON_CONFIG += CFLAGS="-O2" CXXFLAGS="-O2"
EOF

make -C "$MCM_DIR" -j"$JOBS"
make -C "$MCM_DIR" install

echo "[toolchain] Verifying strict MIPS-I target..."
"$TOOLCHAIN_DIR/bin/mips-linux-muslsf-gcc" -v 2>&1 | grep -E "Configured with|gcc version"
echo "[toolchain] Done: $TOOLCHAIN_DIR/bin/mips-linux-muslsf-"
