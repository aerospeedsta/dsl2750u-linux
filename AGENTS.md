# AGENTS.md — D-Link DSL-2750U Linux 7.3.6 Firmware

This repository contains the **source-only** Linux 7.3.6 firmware build system for the **D-Link DSL-2750U (RTL8676S / RLX5281, big-endian MIPS-I soft-float, 32 MiB RAM, 8 MiB SPI NOR flash)**.

## Hard Safety Invariants (NEVER VIOLATE)

1. **RAM decompression ceiling**: Uncompressed `vmlinux` + `.bss` MUST end strictly `< 0x80600000` (keep `>= 256 KiB` margin). The stock bootloader decompresses `kernel.lzma` from `0x80600000` into `0x80010000`.
2. **8 MiB SPI NOR flash boundaries**:
   - `mtd0` (`0x000000–0x030000`, 196,608 B): Stock bootloader (`TBSCFG01`) — strictly read-only, NEVER modify or flash.
   - `mtd1` (`<= 1,800,448 B`): Compressed `kernel.lzma` (must pass `test_vendor_lzma` with `rc=0 raw_match=1`).
   - `mtd2` (`<= 4,911,104 B`): `gzip` SquashFS rootfs (`CONFIG_SQUASHFS_ZLIB=y`).
   - `mtd3` (`0x6a0000+`): Stock calibration/user data — total payload end MUST stay `< 0x6a0000`.
3. **Strict MIPS-I ISA audit**: Every kernel (`tools/isa-audit.py kernel`) and userspace binary (`tools/isa-audit.py user`) MUST pass with `rejected=0` (no `ll`/`sc`, no MIPS-II/MIPS32r2, no FPU instructions).
4. **Flashing safety**: Always confirm `<title>Firmware Upgrade</title>` on `http://192.168.1.1/` before uploading a `.img`, and NEVER set `force_upgrade`.
5. **Zero secrets & zero binaries in git**: Never commit `local/`, `build/`, `downloads/`, `toolchain/`, `hardware_capture/`, `.img` files, compiled ELFs/modules, Wi-Fi PSKs, WireGuard private keys, or personal SSH public keys.
6. **Privilege separation**: BusyBox `httpd` runs as non-root `cfguser` (UID/GID 1000). Root-owned `router-apply` / `router-applyd` MUST parse `/tmp/router-cfg/router.conf` strictly as data via `router-config.awk` — NEVER `source` or `eval` user config.

## Hardware Quirks (Do Not Regress)

- **RTL8676S Ethernet Switch (`chip 0x6333`)**:
  - Physical **LAN4** = switch **port 0** (`BIT(0)`, `WAN_VID=9` → Linux `wan0`).
  - Physical **LAN1–LAN3** = switch **ports 1–3** (`LAN_VID=8` → Linux `eth0`).
  - Unknown 802.1Q VLANs (e.g. `eth0.20`) are trapped to CPU via `SWTCR0 |= BIT(15)` (`EnUkVIDtoCPU`).
- **Onboard `RTL8192EE` 25 MHz crystal**: Write `0x78=0x002a`, `0x28=0x05`, `0x78 &= ~BIT(21)` **after** `RTL8192E_NIC_ENABLE_FLOW`. Load with `ips=0`.
- **RTL8676S USB 2.0**: Both `rtl_ehci_pdata` and `rtl_ohci_pdata` use `.big_endian_mmio = 0`, `.big_endian_desc = 0`. Load `ehci-platform` + `ohci-platform` together for hotplug detection.
- **AC600 (`2357:011e`, `rtw88_8821au`)**: Keep upstream 128-slot `kcalloc` DMA ring in `rtw88/usb.c` (do NOT replace with single 4-byte `kmalloc` on non-coherent MIPS) and keep upstream `rtw_mac_power_switch` `REG_CR == 0xea` check in `rtw88/mac.c`.
- **Module load order**: Always load `nf_defrag_ipv4` + `nf_defrag_ipv6` before `nf_conntrack`, and `libchacha` + `libpoly1305` + `libchacha20poly1305` + `libcurve25519` + `ip_tunnel` + `udp_tunnel` + `ip6_udp_tunnel` before `wireguard`.

## Skills
See `.agents/skills/`:
- `dsl2750u-build`: Building the strict MIPS-I toolchain, kernel, patches, userspace, and verified `.img` packages.
- `dsl2750u-flash-verify`: Flashing via HTTP recovery, SSH/Web UI live verification, switch/Wi-Fi diagnostics, and host NIC workarounds.
