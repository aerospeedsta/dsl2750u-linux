#!/usr/bin/env bash
# Stage 3: Download Linux (from versions.env), apply kernel/patches/*.patch, build vmlinux + modules,
# run strict MIPS-I ISA audit, verify .bss < 0x80600000, and strip .ko modules into rootfs.
set -euo pipefail

ROOT_DIR="${ROOT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
# shellcheck source=../versions.env
. "$ROOT_DIR/versions.env"

BUILD_DIR="${BUILD_DIR:-$ROOT_DIR/build}"
DL_DIR="${DL_DIR:-$ROOT_DIR/downloads}"
TOOLCHAIN_DIR="${TOOLCHAIN_DIR:-$ROOT_DIR/toolchain}"
JOBS="${JOBS:-$(nproc)}"

KVER="$LINUX_VER"
KMAJOR="${KVER%%.*}"
KSRC="$BUILD_DIR/linux-$KVER"
KOUT="$BUILD_DIR/kernel-$KVER"
STAGE="$BUILD_DIR/rootfs"

if [ -n "${CROSS_COMPILE:-}" ]; then
  CC_PREFIX="$CROSS_COMPILE"
elif [ -x "$TOOLCHAIN_DIR/bin/mips-linux-muslsf-gcc" ]; then
  CC_PREFIX="$TOOLCHAIN_DIR/bin/mips-linux-muslsf-"
else
  echo "ERROR: No MIPS-I cross-compiler found. Run ./build.sh --toolchain or set CROSS_COMPILE." >&2
  exit 1
fi

TARBALL="$DL_DIR/linux-$KVER.tar.xz"
if [ ! -f "$TARBALL" ]; then
  echo "[kernel] Downloading linux-$KVER.tar.xz ..."
  curl -fsSL "https://cdn.kernel.org/pub/linux/kernel/v${KMAJOR}.x/linux-$KVER.tar.xz" -o "$TARBALL.tmp"
  mv "$TARBALL.tmp" "$TARBALL"
fi

if [ ! -f "$KSRC/.patched" ]; then
  echo "[kernel] Extracting and patching linux-$KVER ..."
  rm -rf "$KSRC"
  tar -xJf "$TARBALL" -C "$BUILD_DIR"
  for p in "$ROOT_DIR"/kernel/patches/*.patch; do
    echo "[kernel] Applying $(basename "$p") ..."
    patch -p1 --batch -d "$KSRC" -i "$p"
  done
  touch "$KSRC/.patched"
fi

mkdir -p "$KOUT" "$STAGE/lib/modules"
cp "$ROOT_DIR/kernel/config-7.3.6" "$KOUT/.config"
make -C "$KSRC" O="$KOUT" ARCH=mips CROSS_COMPILE="$CC_PREFIX" olddefconfig

echo "[kernel] Building vmlinux and modules (-j$JOBS) ..."
make -C "$KSRC" O="$KOUT" ARCH=mips CROSS_COMPILE="$CC_PREFIX" -j"$JOBS" vmlinux modules

echo "[kernel] Running strict MIPS-I ISA audit ..."
python3 "$ROOT_DIR/tools/isa-audit.py" kernel "$KOUT/vmlinux"

echo "[kernel] Checking RAM decompression ceiling (.bss end < 0x80600000) ..."
"${CC_PREFIX}readelf" -W -S "$KOUT/vmlinux" | python3 -c '
import sys
for line in sys.stdin:
    parts = line.split()
    if ".bss" in parts:
        idx = parts.index(".bss")
        addr = int(parts[idx + 2], 16)
        size = int(parts[idx + 4], 16)
        end = addr + size
        margin = 0x80600000 - end
        print(f"[kernel] .bss end=0x{end:08x} (margin below 0x80600000: {margin} bytes)")
        if end >= 0x80600000:
            sys.exit("ERROR: vmlinux + .bss exceeds 0x80600000!")
        sys.exit(0)
sys.exit("ERROR: .bss section not found in vmlinux!")
'

echo "[kernel] Creating vmlinux.bin and stripping .ko modules into $STAGE/lib/modules/ ..."
"${CC_PREFIX}objcopy" -O binary "$KOUT/vmlinux" "$KOUT/vmlinux.bin"
find "$KOUT" -name '*.ko' -print0 | while IFS= read -r -d '' ko; do
  "${CC_PREFIX}strip" --strip-unneeded -o "$STAGE/lib/modules/$(basename "$ko")" "$ko"
done
echo "[kernel] Done."
