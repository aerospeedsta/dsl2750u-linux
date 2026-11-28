# D-Link DSL-2750U — Modern Linux 7.3.6 Firmware

Source-only, reproducible firmware build system porting **mainline Linux 7.3.6** and a hardened static **MIPS-I `musl`** userspace to the **D-Link DSL-2750U (RTL8676S / RLX5281, big-endian MIPS-I soft-float, 32 MiB RAM, 8 MiB SPI NOR flash)**.

## Key Features
- **Mainline Linux 7.3.6** with full RTL8676S board support (RLX5281 cache/TLB, IRQ, timer, UART, SPI NOR RO flash, PCIe, EHCI+OHCI USB 2.0, hardware-isolated Ethernet switch).
- **Hardware-Isolated Wired WAN on LAN4 (`wan0`)**: Splits physical LAN4 (`switch port 0`, `VID=9`) from LAN1–LAN3 (`eth0`, `VID=8`), verified at **34+ Mbps** with `sch_fq_codel`.
- **Dual-Band Wi-Fi**:
  - Onboard 2.4 GHz `RTL8192EE` (`hostapd 2.11`) with 5 upstream big-endian MIPS / AP-mode fixes.
  - USB 2.0 5 GHz AC600 (`rtw88_8821au`, e.g. TP-Link Archer T2U Nano `2357:011e`) for 5 GHz uplink or dual-band AP.
- **Isolated TV / IoT VLAN (`br-vlan`, `192.168.20.1/24`)**: Bridges 802.1Q tagged `eth0.20` plus 1-click Wi-Fi band assignment (`2.4 GHz`, `5 GHz`, or `Both`) from the Web UI.
- **Smart-TV Adblock & DNS Anti-Bypass**: `dnsmasq 2.91` with sanitized blocklist updater + `nftables` blocking forwarded DNS (ports 53 & 853) on the TV VLAN.
- **WireGuard VPN (`wireguard.ko` + `wg`)**: Policy-based routing (`fwmark 0x66` → table 66) so only the isolated TV/IoT VLAN routes through WireGuard (e.g. Cloudflare WARP at MTU 1280) while LAN stays direct.
- **Hardened Management**: Non-root `cfguser` (UID/GID 1000) BusyBox `httpd`, data-only config parser (never `source`), salted SHA-256 Web UI login (`HttpOnly; SameSite=Strict`), PBKDF2-HMAC-SHA1 Wi-Fi PMKs (zero plaintext passwords in flash), and Dropbear `2026.94 -s` key-only SSH.

## Quick Start (Any x86_64 or ARM64 Linux Host)

### 1. Install host build dependencies
```bash
sudo apt install -y git curl make gcc g++ bc bison flex libssl-dev libelf-dev \
  squashfs-tools python3 patch xz-utils bzip2
```

### 2. Optional: Add your local router config & SSH keys (gitignored)
```bash
mkdir -p local
cp rootfs-overlay/etc/router.conf.example local/router.conf
# Edit local/router.conf (Wi-Fi SSID/PMK, optional WireGuard keys)
cp ~/.ssh/id_rsa.pub local/authorized_keys
```

### 3. Build everything
```bash
./build.sh --all
```
Or run individual stages (`--toolchain`, `--userspace`, `--kernel`, `--pack`). If you already have a strict MIPS-I cross-compiler, pass `CROSS_COMPILE=/path/to/mips-linux-gnu- ./build.sh --kernel --pack`.

### 4. Flash via Stock HTTP Recovery (0% brick risk)
1. Power off the DSL-2750U, hold **Reset**, power on for ~10s, connect to LAN1 (`192.168.1.x`).
2. Confirm `<title>Firmware Upgrade</title>` on `http://192.168.1.1/`.
3. Upload `build/dsl2750u-linux7.3.6-<ver>.img` (**never** check `force_upgrade`):
   ```bash
   curl -sS --max-time 5 http://192.168.1.1/ | grep -q "Firmware Upgrade" && \
   curl -sS -i --max-time 180 -F "filename=@build/dsl2750u-linux7.3.6-v24.5.img" http://192.168.1.1/
   ```
4. Wait ~95 seconds for SPI NOR write + reboot, then open `http://192.168.1.1/` (`admin` / `admin`).

## Repository Layout
- `kernel/patches/` — 4 clean split patches against upstream Linux `7.3.6` + `kernel/config-7.3.6`
- `rootfs-overlay/` — Pure text scripts, Web UI (`www/`), and sanitized config templates (zero binaries/secrets)
- `scripts/` & `build.sh` — Reproducible 4-stage build pipeline
- `tools/` — `pack_tbs.py`, `isa-audit.py`, `test_vendor_lzma.c`, `test_qemu.py`, tiny C helpers (`insmod`, `rmmod`, `wifi_scan`, `sysupgrade`)
- `docs/` — [BOOTLOADER-CONTRACT.md](docs/BOOTLOADER-CONTRACT.md), [UPSTREAM_PATCHES.md](docs/UPSTREAM_PATCHES.md), [USER_GUIDE.md](docs/USER_GUIDE.md)
