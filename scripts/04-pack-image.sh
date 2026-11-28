#!/usr/bin/env bash
# Stage 4: Merge rootfs-overlay + local/ secrets, build gzip SquashFS, pack TBS .img,
# verify vendor LZMA decompression roundtrip, and write SHA-256.
set -euo pipefail

ROOT_DIR="${ROOT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
# shellcheck source=../versions.env
. "$ROOT_DIR/versions.env"

BUILD_DIR="${BUILD_DIR:-$ROOT_DIR/build}"
VERSION="${VERSION:-v24.5}"
KOUT="$BUILD_DIR/kernel-$LINUX_VER"
STAGE="$BUILD_DIR/rootfs"
OUT_IMG="$BUILD_DIR/dsl2750u-linux${LINUX_VER}-$VERSION.img"

# Build host test_vendor_lzma if vendor LzmaDecode.c is present
TEST_LZMA="$BUILD_DIR/test_vendor_lzma"
if [ -f "$ROOT_DIR/tools/lzma_stub/LzmaDecode.c" ] && [ ! -x "$TEST_LZMA" ]; then
  echo "[pack] Building host test_vendor_lzma ..."
  cc -O2 -I "$ROOT_DIR/tools/lzma_stub" \
    "$ROOT_DIR/tools/test_vendor_lzma.c" "$ROOT_DIR/tools/lzma_stub"/*.c \
    -o "$TEST_LZMA"
fi

echo "[pack] Applying source-only rootfs-overlay ..."
cp -a "$ROOT_DIR/rootfs-overlay/." "$STAGE/"
mkdir -p "$STAGE/dev" "$STAGE/proc" "$STAGE/sys" "$STAGE/tmp" "$STAGE/var/run" "$STAGE/etc/dropbear" "$STAGE/root/.ssh"

# Apply local secrets if present, otherwise fall back to sanitized example template
if [ -f "$ROOT_DIR/local/router.conf" ]; then
  cp "$ROOT_DIR/local/router.conf" "$STAGE/etc/router.conf"
elif [ ! -f "$STAGE/etc/router.conf" ]; then
  cp "$STAGE/etc/router.conf.example" "$STAGE/etc/router.conf"
fi
if [ -f "$ROOT_DIR/local/authorized_keys" ]; then
  cp "$ROOT_DIR/local/authorized_keys" "$STAGE/root/.ssh/authorized_keys"
  chmod 700 "$STAGE/root/.ssh" && chmod 600 "$STAGE/root/.ssh/authorized_keys"
fi
rm -f "$STAGE/etc/router.conf.example" "$STAGE/root/.ssh/authorized_keys.example"

echo "[pack] Building gzip SquashFS rootfs ..."
mksquashfs "$STAGE" "$BUILD_DIR/rootfs.sqsh" -comp gzip -noappend -all-root

PACK_ARGS=(
  --elf "$KOUT/vmlinux"
  --raw "$KOUT/vmlinux.bin"
  --rootfs "$BUILD_DIR/rootfs.sqsh"
  --out-img "$OUT_IMG"
  --out-kernel-lzma "$BUILD_DIR/kernel.lzma"
)
if [ -f "$ROOT_DIR/hardware_capture/mtd0.A.bin" ] && [ -f "$ROOT_DIR/hardware_capture/mtd3.A.bin" ]; then
  PACK_ARGS+=(
    --out-qemu-flash "$BUILD_DIR/qemu_flash_8M.bin"
    --mtd0 "$ROOT_DIR/hardware_capture/mtd0.A.bin"
    --mtd3 "$ROOT_DIR/hardware_capture/mtd3.A.bin"
  )
fi

python3 "$ROOT_DIR/tools/pack_tbs.py" "${PACK_ARGS[@]}"
if [ -x "$TEST_LZMA" ]; then
  "$TEST_LZMA" "$BUILD_DIR/kernel.lzma" "$KOUT/vmlinux.bin"
else
  python3 - "$BUILD_DIR/kernel.lzma" "$KOUT/vmlinux.bin" <<'EOF'
import lzma, struct, sys
comp = open(sys.argv[1], "rb").read()
raw = open(sys.argv[2], "rb").read()
props, dict_sz, unc_sz = struct.unpack("<BIQ", comp[:13])
assert props == 0x5d, f"unexpected LZMA props: 0x{props:02x}"
assert dict_sz <= 8 * 1024 * 1024, f"LZMA dict too large for bootloader: {dict_sz}"
assert unc_sz == len(raw), f"LZMA uncompressed size mismatch: {unc_sz} != {len(raw)}"
assert lzma.decompress(comp, format=lzma.FORMAT_ALONE) == raw, "LZMA roundtrip mismatch"
print(f"python3 lzma FORMAT_ALONE verify OK: props=0x{props:02x} dict={dict_sz} raw_match=1 ({len(raw)} bytes)")
EOF
fi
sha256sum "$OUT_IMG" > "$OUT_IMG.sha256"
cat "$OUT_IMG.sha256"
echo "[pack] Ready to flash via HTTP recovery: $OUT_IMG"
