# DSL-2750U (RTL8676S) Real Hardware & Bootloader Contract

Verified directly against our physical router (`90:8d:78:89:f5:76`, read-only SSH capture in `hardware_capture/`).

## 1. Verified Physical Hardware Identity

| Component | Verified Value | Source |
|---|---|---|
| SoC / System | `RTL8676S` | `/proc/cpuinfo` |
| CPU Model | `56321` (`0xdc01`, RLX5281), 64 TLB entries, MIPS16 present, 448.92 BogoMIPS | `/proc/cpuinfo` |
| RAM | 32 MiB (`0x00000000` – `0x01ffffff`), `mem=32M` | `/proc/iomem`, `/proc/cmdline` |
| SPI Flash | 8 MiB (`0x000000` – `0x800000`), 64 KiB erase blocks (`0x10000`) | `/proc/mtd`, `mtd0..3` |
| Wi-Fi Radio | **`RTL8192EnB`** (RTL8192EE B-cut, 2T2R, PCIe IRQ 14, MAC `90:8D:78:89:F5:7F`) | `/proc/wlan0/mib_rf`, `/proc/interrupts` |
| Wi-Fi Calibration | `xcap=30`, `ther=38`, `pa_type=0`, full CCK/HT40/HT20/OFDM TX power tables captured | `hardware_capture/wlan0_proc.txt` |
| Ethernet Switch | RTL8676 switch, IRQ 15 (`vport1..4`; physical LAN1 = `vport4`, LAN3 = `vport2`) | `/proc/interrupts`, `ifconfig -a` |
| Serial UART | `ttyS0` (`0x18002100`, IRQ 13, `115200 8N1`) | `/proc/cmdline`, `/proc/interrupts` |
| USB | OHCI (`0xb8020000`) + EHCI (`0xb8021000`), IRQ 10 | `/proc/iomem`, `/proc/interrupts` |
| Reset Button | IRQ 16 (`Button`) | `/proc/interrupts` |

## 2. Verified 8 MiB SPI Flash Map

From `/proc/cmdline` (`mtdparts=rtl8676_spiflash:196608(boot),1800448(kernel),4911104(rootfs),-(data)`), `/proc/mtd`, and live `TBSCFG01` at `mtd0+0x101ac` (mirrored at `mtd0+0x201ac`):

| Partition | Flash Offset | Size (hex) | Size (bytes) | Notes |
|---|---:|---:|---:|---|
| `mtd0` (`boot`) | `0x000000` | `0x030000` | 196,608 | **NEVER TOUCH.** Sector 0 (`0x00000`–`0x0ffff`): TBS bootloader (`0x2f70` LZMA stage -> 102,976 B). Sectors 1 & 2 (`0x10000`, `0x20000`): redundant `TBSCFG01` + `tbs_app_cfg`. |
| `mtd1` (`kernel`) | `0x030000` | `0x1b7900` | 1,800,448 | Stock LZMA kernel (`first_kernel_len = 0x1b78c5`, 59 B `0xff` pad). |
| `mtd2` (`rootfs`) | `0x1e7900` | `0x4af000` | 4,911,104 | Stock SquashFS (`hsqs`). |
| `mtd3` (`data`) | `0x696900` | `0x169700` | 1,480,448 | Non-`0xff` user/config data starts at `mtd3+0x9700` = flash `0x6a0000` (64 KiB aligned). |
| **Total** | `0x000000` | `0x800000` | **8,388,608** | Exact 8 MiB. All 4 partitions backed up double-pass in `hardware_capture/`. |

### Hard Storage Invariants
1. **Bootloader protection**: `mtd0` (`0x000000`–`0x02ffff`) is untouched.
2. **Data partition ceiling**: `kernel + padding + rootfs` MUST end `<= 0x696900` (total payload `<= 6,711,552` bytes; hard erase-block ceiling before `0x6a0000` is `6,750,208` bytes).
3. **Conservative slot budget**: Keep compressed `kernel.lzma <= 1,800,448` bytes and `rootfs.sqsh <= 4,911,104` bytes.

## 3. Verified Bootloader RAM & Boot Contract (`TBS bootloader V1.0 Build30862`)

Verified directly by disassembling `hardware_capture/mtd0_lzma_2f70.bin` (decompressed from `mtd0+0x2f70`) and cross-checking `RTL8676xx/src/boot/tbsboot/`:

- **Bootloader runtime RAM**: `0x81c00000` – `0x82000000` (top 4 MiB of 32 MiB RAM).
- **Command line buffer**: `0x80001000` (`BOOTARGS_OFFSET = 0x1000`). Bootloader writes:
  `console=ttyS0,115200 mem=32M root=31:2 mtdparts=rtl8676_spiflash:<boot>(boot),<kernel>(kernel),<rootfs>(rootfs),-(data)`
- **Compressed image temp buffer**: `0x80600000` (`KERNEL_TMP_OFFSET = 0x600000`). Bootloader reads `kernel + padding + rootfs` here to verify `first_image_checksum`.
- **Kernel decompression target & entry**: `0x80010000` (`KERNEL_OFFSET = 0x10000`). Bootloader runs `uncompressLZMA(0x80010000, 0x80600000)` and jumps to `((void (*)(void))0x80010000)()`.

### Hard Memory Invariants
1. **Uncompressed kernel + BSS MUST end strictly below `0x80600000`** (`raw_end < 0x600000` physical, i.e., `<= 0x5f0000` = 6,225,920 bytes from `0x10000`). Anything larger overwrites the compressed LZMA input stream at `0x80600000` during boot.
2. **Compressed payload (`kernel + padding + rootfs`) at `0x80600000`** must fit well below `0x81c00000` (`22 MiB` window; an `<= 6.7 MiB` payload ends `<= 0x80cb0000`).
3. **LZMA-alone header**: Must use `lc=3, lp=0, pb=2, dict=8 MiB` (`5d 00 00 80 00`) with an **explicit 8-byte little-endian uncompressed size** (not `-1` / unknown).

## 4. Verified TBS Image Tail (`TBSTLV01`, 160 bytes) & Checksum

- Algorithm (`cksum.c`): Reflected CRC-32 table (`0xedb88320`) with MSB-first left-shift loop, followed by length bytes (LSB-first while `len > 0`), bitwise inverted (`~crc`).
- Verified 3/3 bit-exact matches:
  - Live `mtd1 + mtd2` = `0x220a4618` (matches `TBSCFG01` in `mtd0+0x101ac`)
  - Stock v1.22 `.img` payload = `0xf770f160`, full file = `0x484466a8`
- Required tail identity fields for this board:
  - `board_id`: `DSL-2750U`
  - `version`: `R2`
  - `product`: `RTL8676S`
  - `img_type`: `1` (`TYPE_SINGLE_IMG`)
  - `tail_version`: `TBSTLV01`

## 5. Verified Recovery Paths in `mtd0`

- **HTTP crash-recovery (Ethernet)**: Holding reset button during power-on (`Button: pressed down!`) starts the bootloader's built-in HTTP server on `192.168.1.1` (`HTTP/1.0 200 OK`, multipart firmware upload form).
- **Serial console (`115200 8N1`, `RTL8676# `)**: Supports `booth` (TFTP RAM-boot without writing flash), `tftp`, `bootm`, `unlzma`, `savet`/`saveb`, `savex` (xmodem).

## 6. Real-Hardware Bugs Found in Earlier `pi/` Kernel Code (Fixed in `modern_fw/`)

1. **`flash.c` hardcoded fake partitions & wrong MTD name**: Used `"rtl8676-spi"` and fixed offsets (`boot=0x10000`, `kernel=0..0x1b7200`, `rootfs=0x1b7200`) instead of `"rtl8676_spiflash"` + `cmdlinepart`. On real hardware, `root=31:2` would fail to mount SquashFS.
2. **`flash.c` missing `SFCSR_SPI_RDY` (`BIT(27)`) polling & unpolled writes**: Real SPI NOR requires polling `SFCSR_SPI_RDY` on reads and `WIP` on writes. Fixed by polling `SFCSR_SPI_RDY` and making all MTD partitions **read-only** in the bring-up kernel.
3. **`ethernet.c` hardcoded to switch port 1 (`BIT(1)`) only**: On the physical DSL-2750U, LAN1 is `vport4` and LAN3 is `vport2`. Fixed to check link and transmit across all 4 LAN ports (`0x1e`, ports 1–4).
4. **Embedded initramfs + `rtl8192ee` overflowed `0x80600000`**: `ee-bind`'s uncompressed kernel+BSS reached `0x670f48` (> `0x600000`). Fixed by moving userspace + firmware into SquashFS (`mtd2`) so uncompressed kernel+BSS stays strictly below `0x80600000`.
