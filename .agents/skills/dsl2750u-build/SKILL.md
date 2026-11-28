---
name: dsl2750u-build
description: Build, patch, ISA-audit, and pack mainline Linux 7.3.6 firmware and strict MIPS-I soft-float musl userspace for the D-Link DSL-2750U (RTL8676S / RLX5281).
---

# DSL-2750U Firmware Build & Patch Skill

Use this skill for modifying kernel patches, rebuilding `vmlinux`/`.ko` modules, compiling static MIPS-I userspace binaries, auditing ELF instructions, and packing bootloader-verified TBS `.img` files.

## 1. Unified Build Pipeline
```bash
# Full clean build from scratch (toolchain -> userspace -> kernel -> pack)
./build.sh --all

# Fast incremental kernel + image rebuild (reusing existing toolchain)
CROSS_COMPILE=/path/to/mips-linux-muslsf- ./build.sh --kernel --pack
```

## 2. Strict MIPS-I Toolchain Rules
- **NEVER** use Debian's default `gcc-mips-linux-gnu` for static userspace: its `libgcc.a` targets `mips32r2` hard-float and traps with `SIGILL` on RLX5281.
- Build via `scripts/01-build-toolchain.sh` (`musl-cross-make` with `TARGET=mips-linux-muslsf` and `GCC_CONFIG="--with-arch=mips1 --with-abi=32 --with-float=soft"`).
- Standard userspace flags: `-march=mips1 -msoft-float -EB -Os -static`.

## 3. Mandatory Verification Gates (Every Build)
1. **ISA audit**:
   ```bash
   python3 tools/isa-audit.py kernel build/kernel-7.3.6/vmlinux
   python3 tools/isa-audit.py user build/rootfs/bin/busybox build/rootfs/usr/sbin/dropbear
   ```
   Must report `rejected=0`.
2. **RAM ceiling**: `.bss` end in `readelf -S build/kernel-7.3.6/vmlinux` MUST be `< 0x80600000`.
3. **Flash ceiling & LZMA roundtrip**:
   - `tools/pack_tbs.py` must print `=== TBS_PACK_OK ===` with flash end `< 0x6a0000`.
   - `build/test_vendor_lzma build/kernel.lzma build/kernel-7.3.6/vmlinux.bin` must print `rc=0 (0=OK), raw_match=1`.

## 4. Updating Kernel Patches
1. Edit inside `build/linux-7.3.6/`.
2. Rebuild and verify with `./build.sh --kernel --pack`.
3. Export clean unified diffs back into `kernel/patches/` (`0001`..`0004`) and verify `patch -p1 --dry-run` applies cleanly against pristine `linux-7.3.6.tar.xz`.
4. Note: When running `make M=drivers/...` out-of-tree with `O=...`, verify whether `.ko` outputs land in `build/linux-7.3.6/drivers/...` vs `build/kernel-7.3.6/drivers/...` before stripping!
