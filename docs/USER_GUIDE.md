# DSL-2750U Linux 7.3.6 owner's manual

This image is Linux 7.3.6 for one D-Link DSL-2750U (RTL8676S / RLX5281). The running web UI verifies firmware. It does not write flash. The stock bootloader's HTTP recovery page is the flash path. Linux's SPI NOR driver is read-only, so a bad image cannot be repaired from the running system.

Hardware identity, the flash map, and the boot RAM limits below are the values in `modern_fw/BOOTLOADER-CONTRACT.md`.

## 1. Hardware

| Item | Value |
|---|---|
| SoC | RTL8676S, chip id `0x6333` (also recognized: `0x0562`) |
| CPU | RLX5281, big-endian MIPS-I, 32 MiB RAM (`mem=32M`) |
| Flash | 8 MiB SPI NOR, 64 KiB erase blocks |
| Wired Ethernet | On-chip switch, Linux device `eth0`, IRQ 15 |
| 2.4 GHz radio | Onboard RTL8192EE, PCIe, IRQ 14. MAC programmed by `router-apply` is `90:8d:78:89:f5:7f` |
| 5 GHz radio | USB AC600, driver `rtw88_8821au` (a `/sys/class/net/wlan*` device whose driver link contains `rtw88`) |
| USB | OHCI `0x18020000` and EHCI `0x18021000`, shared IRQ 10 |
| Serial | `ttyS0`, 115200 8N1 |
| Management IPv4 | `192.168.1.1/24` until a successful apply moves it to `br0` |

`rcS` sets `eth0` to `90:8d:78:89:f5:76` and `192.168.1.1/24` before it starts SSH or the web UI.

## 2. Flash and RAM limits

Do not relax these. The bootloader and the data area sit in the same 8 MiB chip as the kernel.

| Region | Offset | Size | Rule |
|---|---:|---:|---|
| `mtd0` boot | `0x000000`–`0x02ffff` | 196,608 bytes | Never write. The TBS bootloader and the two `TBSCFG01` copies live here. |
| `mtd1` kernel | `0x030000` | 1,800,448 bytes stock | Compressed `kernel.lzma` stays inside this budget. |
| `mtd2` rootfs | `0x1e7900` | 4,911,104 bytes stock | gzip SquashFS. |
| `mtd3` data | `0x696900` | 1,480,448 bytes | Non-`0xff` user data starts at flash `0x6a0000` (`mtd3 + 0x9700`). |
| Whole chip | `0x000000`–`0x7fffff` | 8,388,608 bytes | |

`arch/mips/rtl8676/flash.c` registers the chip as `rtl8676_spiflash` with `MTD_CAP_ROM | MTD_NO_ERASE` and no write or erase method. Every fallback partition, including `boot`, has `mask_flags = MTD_WRITEABLE`. Linux cannot modify `mtd0` or any other partition.

Two ceilings, different units:

- **RAM, `0x600000`.** The bootloader decompresses LZMA with input at `0x80600000` (`KERNEL_TMP_OFFSET`) and output at `0x80010000`. Uncompressed kernel plus `.bss` must end strictly below `0x80600000`. A larger image overwrites its own compressed input during boot.
- **Flash, `0x6a0000`.** Payload (kernel + padding + rootfs, not the 160-byte TBS tail) must not enter the data that starts at `0x6a0000`. `sysupgrade` enforces payload length `<= 0x6a0000 - 0x030000` (`0x670000`, 6,750,208 bytes). The stock partition table ends the rootfs earlier, at `0x696900`. Stay inside the stock `mtd1` and `mtd2` sizes above unless the bootloader partition table is intentionally rebuilt.

The bootloader also checks a TBS CRC of `kernel + padding + rootfs` while that image sits at `0x80600000`. The LZMA header must be `lc=3, lp=0, pb=2`, dictionary 8 MiB, with an explicit 8-byte little-endian uncompressed size.

## 3. Boot services

`/etc/init.d/rcS` always starts, in order, before Wi-Fi:

1. `lo` and `eth0` at `192.168.1.1/24`.
2. Dropbear **2026.94** (`/usr/sbin/dropbear`), port 22, host key `/etc/dropbear/dropbear_ed25519_host_key`. The SSH account is `root` (`/etc/passwd`).
3. BusyBox `httpd -u cfguser -p 80 -h /www`.
4. `router-applyd`.

The web root and `/etc/router.conf` are on the read-only SquashFS. At boot, `rcS` copies `/etc/router.conf` to `/tmp/router-cfg/router.conf` (tmpfs, mode 640, owner `cfguser`). Apply writes that tmpfs copy. A reboot loads the copy that was baked into the image.

## 4. Sign-in and the security model

### Web login

The login page is `/` (`www/index.html`). The form posts to `/cgi-bin/login`. The username field defaults to `admin`, which is the name in `/etc/webui.passwd`.

`/etc/webui.passwd` is one line: `username:salt:digest`. The login CGI computes `sha256(salt || password)` and compares the hex digest. This is one salted SHA-256, not PBKDF2. A mismatch returns 401 and the same error text as a bad username.

On success the CGI creates a session file under `/tmp/webui-sessions` (mode 700, owner `cfguser`). The token is 16 bytes from `/dev/urandom`, printed as 32 hex digits. The cookie is:

```text
Set-Cookie: sid=<32 hex>; Path=/; HttpOnly; SameSite=Strict
```

`session_id()` accepts the cookie only when there is exactly one `sid` attribute, the token is 32 hex digits, and `/tmp/webui-sessions/<sid>` is a regular file (not a symlink). Other CGI scripts call `require_session()` and answer `401 Unauthorized` / `Sign in to continue.` when that check fails. Logout (`POST /cgi-bin/logout`) deletes the file and sends `Max-Age=0`.

`httpd` runs as `cfguser`, UID 1000, GID 1000, shell `/bin/false`, home `/tmp/router-cfg`. Configuration CGI does not run as root.

`router-apply` itself refuses to run unless it is uid 0 and has no arguments. When it reads a new config it does not open `/tmp/router-cfg/router.conf` as root. It runs `setuidgid cfguser dd` under `timeout -k 1 2`, one block of at most 8193 bytes, into a private snapshot, then validates that snapshot. The same `router-apply --check <file>` validator runs as `cfguser` from `/cgi-bin/apply` before the file is published.

### Wi-Fi keys in `/etc/router.conf`

`UPLINK_PSK`, `AP_PSK`, `AP2G_PSK`, and `AP5G_PSK` accept three shapes (`valid_psk()`):

| Stored value | Applied as |
|---|---|
| empty | Uplink uses `key_mgmt=NONE`. An AP SSID still requires a key (`valid_ap`). |
| 64 hexadecimal digits | The 256-bit PMK. hostapd gets `wpa_psk=<hex>`. wpa_supplicant gets `psk=<hex>`. No PBKDF2 is run on this form. |
| 8–63 characters | A passphrase. hostapd gets `wpa_passphrase=`. wpa_supplicant gets a quoted `psk=`. Those daemons derive the PMK. |

The image's `/etc/router.conf` stores 64-hex PMKs. A 64-hex PMK is the value WPA defines as PBKDF2-HMAC-SHA1 of the passphrase, 4096 iterations, salt = SSID. This tree stores that result. It does not compute PBKDF2 itself. The status page does not echo secret fields back into the form; a blank password field means "keep the saved key".

AP crypto in `start_ap()` is WPA2-PSK CCMP (`wpa=2`, `wpa_key_mgmt=WPA-PSK`, `rsn_pairwise=CCMP`). The SSID is written as `ssid2=` hex.

### What the web UI will not do

The Firmware tab says flashing is disabled. `/cgi-bin/upgrade` only calls `sysupgrade --check-only`. `sysupgrade` without `--check-only` exits with `flashing is disabled: stock boot metadata is in protected mtd0`.

## 5. Flashing and image checks

### Bootloader HTTP recovery

This is the path that writes the chip. Hold the reset button while applying power. The bootloader prints `Button: pressed down!` and serves HTTP on `192.168.1.1` (`HTTP/1.0 200 OK`, multipart upload). Confirm the page title is `Firmware Upgrade` before uploading a `.img`. Do not enable `force_upgrade`.

The project upload used against that page is a multipart field named `filename`. After the upload, wait for the SPI erase, write, and reboot. The running Linux image cannot unbrick a bad write: its MTD driver is read-only, and `mtd0` is the bootloader.

### `sysupgrade --check-only` from the Firmware tab

The page posts the raw `.img` to `/cgi-bin/upgrade?sha256=<64 hex>` with `Content-Type: application/octet-stream` and header `X-Router-Request: upgrade`. The CGI rejects a missing session, a non-POST, the wrong request header, a size that is not a decimal number, a file shorter than or equal to 160 bytes, and a file larger than `0x670000 + 160`.

`usr/sbin/sysupgrade` (`modern_fw/tools/userspace/sysupgrade.c`) then checks, and does not program flash:

1. The file is a regular file, opened with `O_NOFOLLOW`. Size is greater than 160 and at most `0x670000 + 160`.
2. The last 160 bytes are a `TBSTLV01` tail: board id `DSL-2750U`, product `RTL8676S`, image type `1`, and the tail's payload-length field equals the file size minus 160.
3. Kernel and rootfs offset/length fields sit inside that payload, both lengths non-zero, kernel before rootfs, no range past the end of the payload.
4. **Payload CRC32.** The TBS algorithm: build the reflected table for polynomial `0xedb88320`, update with a left shift (`crc = (crc << 8) ^ table[(crc >> 24) ^ byte]`), append the length least-significant byte first, then invert. The payload CRC covers the bytes before the tail and uses the payload length. It must match the big-endian word at tail offset 28.
5. **File CRC32.** Continue from that CRC state over the first 156 bytes of the tail (not the CRC word itself), finish with length `payload + 156`, and compare with the big-endian word at tail offset 156.
6. **SHA-256**, when `--sha256` is passed. The web UI always passes it. `sha256sum` reads the same open file on stdin. The digest must be 64 hex digits; `A`–`F` are folded to lower case. The tool does not reopen the path.

Success prints `Firmware image verified.`

## 6. The five Wi-Fi modes

`MODE` in `/etc/router.conf` is one of five strings. `router-apply` `validate()` is the authority. The 2.4 GHz NIC is the onboard `rtl8192ee` device. The 5 GHz NIC is the USB `rtw88` device. Empty `AP2G_*` / `AP5G_*` SSID and PSK inherit `AP_SSID` and `AP_PSK`.

| `MODE` | 2.4 GHz | 5 GHz | Uplink |
|---|---|---|---|
| `uplink5g_ap2g` | AP | client | 5 GHz, the `freq_list` in `start_uplink()` (5180 through 5885 MHz) |
| `dual_ap` | AP | AP | none |
| `ap5g_only` | down | AP | none |
| `ap2g_only` | AP | down | none |
| `uplink2g_ap5g` | client | AP | 2.4 GHz, no `freq_list` |

`rtl8192ee` is loaded only for a 2.4 GHz AP or a 2.4 GHz uplink, and only with `ips=0`. USB comes up as `nls_base`, `usb-common`, `usbcore`, then the EHCI and OHCI platform modules, then `rtw88_core`, `rtw88_usb`, `rtw88_88xxa`, `rtw88_8821a`, `rtw88_8821au`, `rtw88_8812a`, `rtw88_8812au`.

Channels the validator accepts:

- 2.4 GHz: 1 through 13. Channel 14 is rejected even though the page's number input allows it.
- 5 GHz: 36, 40, 44, 48, 149, 153, 157, 161, 165.

An AP is started only when the LAN bridge came up (`LAN_IF` is `br0`) and the SSID is non-empty. The 2.4 GHz call passes SSID, key, and channel into `start_ap`. The 5 GHz call is:

```sh
start_ap 5g "$IF_AC600" a "$AP5G_SSID" "$AP5G_CHAN"
```

`start_ap` reads the key from argument 5 and the channel from argument 6. This call puts the channel number in the key argument and leaves the channel argument empty.

Uplink uses `wpa_supplicant` and `udhcpc` on the uplink interface. `dual_ap`, `ap5g_only`, and `ap2g_only` set no uplink, so `WAN_IF` stays empty: no DHCP client, no WAN masquerade, and no "drop new traffic from the uplink" rule. The page still labels those modes "WAN".

On any failed bridge setup the script puts `192.168.1.1/24` back on `eth0` and deletes the VLAN it added.

## 7. LAN, TV/IoT VLAN, and `fq_codel`

### Bridge

`setup_bridge()` creates `br0`, copies `eth0`'s MAC onto `br0` before any other port can join, turns STP off, sets forward delay 0, and adds `eth0`. `LAN_IP` (default `192.168.1.1/24`) is assigned to `br0`. If `eth0` still has `192.168.1.1/24`, that address is removed. dnsmasq on the LAN interface serves `x.x.x.50`–`x.x.x.150`, lease 12 hours.

### VLAN

Defaults in the image and on the LAN page: `VLAN_TV_ENABLE=1`, `VLAN_TV_ID=20`, `VLAN_TV_IP=192.168.20.1`, `VLAN_TV_ISOLATE=1`.

`setup_vlan()` runs `vconfig add eth0 <id>` and assigns `VLAN_TV_IP/24` to `eth0.<id>`. The switch VLAN table is programmed for VID 8 only. `EnUkVIDtoCPU` delivers any other tagged VID, including the default 20, to `eth0`. The page labels that device `eth0.20`. The id may be 1–4094, without a leading zero. When the VLAN is enabled, its `/24` must differ from `LAN_IP`'s `/24` and must not be `192.168.1.0/24`. The host octet of either address cannot be 0 or 255.

The switch PVID stays 8, so untagged LAN ports stay on the `br0` network. A VLAN-aware switch has to tag the TV/IoT ports with the configured id.

With `VLAN_TV_ISOLATE=1` the nft table `inet dsl_router` drops forwarding between the VLAN interface and `br0` in both directions. Input on the VLAN is limited to UDP 53, TCP 53, and UDP 67 (DNS and DHCP). Everything else from that interface to the router is dropped. dnsmasq also listens on the VLAN and serves the same `.50`–`.150` range in that `/24`.

### `fq_codel`

`router-apply` loads `sch_fq_codel` and writes `fq_codel` to `/proc/sys/net/core/default_qdisc` before it creates `br0` or the VLAN device. That sysctl is the default qdisc for devices created afterwards. It is not a `tc qdisc replace` on `eth0`.

## 8. WireGuard

`WG_ENABLE=0` in the image. When set to `1`, `validate()` requires:

- `WG_PRIVKEY` and `WG_PEER_PUBKEY` match `^[A-Za-z0-9+/]{43}=$`
- `WG_ADDR` is an IPv4 address with prefix 1–32 (default `10.66.66.2/32`)
- `WG_PEER_ENDPOINT` is `host:port` or `[IPv6]:port`, port 1–65535
- if `WG_VLAN_ONLY=1`, the TV/IoT VLAN is enabled

`WG_VLAN_ONLY` selects which ingress interfaces are marked:

| `WG_VLAN_ONLY` | Firewall mark `0x66` |
|---|---|
| `1` | the VLAN interface only (`eth0.20` with the defaults) |
| `0` | `br0`, and the VLAN interface too when the VLAN is up |

The mark is set in the prerouting mangle chain. `start_wireguard()` adds `ip rule priority 1066 fwmark 0x66 table 66` and a default route in table 66 via `wg0`. The peer `allowed-ips` is `0.0.0.0/0`, persistent keepalive 25. The private key is written to a file inside the apply lock directory, passed to `wg set`, and unlinked. Forwarding drops marked traffic whose output is not `wg0`, so a marked LAN or VLAN flow cannot leave by the uplink. Postrouting masquerades `wg0` and, when an uplink exists, the uplink interface. New connections from `wg0` toward the router or the LAN are dropped; established and related traffic is allowed.

Modules, in this order: `libchacha`, `libpoly1305`, `libchacha20poly1305`, `libcurve25519`, `ip_tunnel`, `udp_tunnel`, `ip6_udp_tunnel`, `wireguard`. The rule add names `CONFIG_IP_ADVANCED_ROUTER` and `CONFIG_IP_MULTIPLE_TABLES`; if it fails, the tunnel is not configured.

If `WG_VLAN_ONLY=1` and the VLAN interface was not created, apply logs `FAILED: WireGuard VLAN unavailable` and does not bring `wg0` up.
