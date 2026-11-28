#!/usr/bin/env python3
"""Boot an existing packed flash image and verify the router over its guest serial console."""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import struct
import subprocess
import sys
import tempfile
import time

from pack_tbs import (BOOT_SIZE, FLASH_SIZE, DATA_START_HARD, MAX_ROOTFS_SLOT,
                      build_tail, tbs_crc32)

MODERN_FW = Path(__file__).resolve().parent
QEMU = (MODERN_FW.parent /
        "pi/network-next/stock-radio-model/ee-bind/qemu/build/qemu-system-mips-stock-probe")
FLASH_NAME = "GAN9.ET235B-B-DL-DSL2750U-R5B036-ME.EN_2T2R.img"
BASE_URL = "http://127.0.0.1"
BUSYBOX_WGET = "busybox timeout 30 busybox wget"
COOKIE = '--header="Cookie: sid=$(cat /tmp/qemu-sid)"'


def cgi_request(endpoint, *, cookie="", post=None, headers="", out="/dev/null"):
    options = f"{cookie} {headers}"
    if post is not None:
        options += (" --header='Content-Type: application/x-www-form-urlencoded;charset=UTF-8'"
                    f" --post-data='{post}'")
    return f"{BUSYBOX_WGET} -SO {out} {options} {BASE_URL}/cgi-bin/{endpoint}"


def valid_stats(output):
    match = re.search(rb"(?m)^\{[^\r\n]+\}\r?$", output)
    if not match:
        return False
    try:
        stats = json.loads(match.group())
        counters = stats["interfaces"]["br0"]
        return (stats["uptime_seconds"] > 0
                and 0 < stats["mem_available_kib"] <= stats["mem_total_kib"]
                and all(type(counters[key]) is int and counters[key] >= 0
                        for key in ("rx_bytes", "tx_bytes")))
    except (ValueError, KeyError, TypeError):
        return False


def firmware_post(sha256, *, authenticated=True,
                  length='"$(wc -c < /tmp/qemu-small.img)"', body="cat /tmp/qemu-small.img"):
    # BusyBox wget --post-file treats its input as text and truncates at NUL.
    cookie = """printf 'Cookie: sid=%s\\r\\n' "$(cat /tmp/qemu-sid)"; """ if authenticated else ""
    return (f"{{ printf 'POST /cgi-bin/upgrade?sha256={sha256} HTTP/1.0\\r\\n'; "
            f"{cookie}printf 'Content-Type: application/octet-stream\\r\\n"
            f"X-Router-Request: upgrade\\r\\nContent-Length: %s\\r\\n\\r\\n' {length}; "
            f"{body}; }} "
            "| busybox timeout 50 nc 127.0.0.1 80")


def firmware_checks(image):
    verifier = "/usr/sbin/sysupgrade --check-only"
    # An upload containing NULs and longer than a single CGI read block.
    payload = bytes(70000)
    tail = build_tail(1, 256, len(payload) - 256, tbs_crc32(payload), len(payload))
    tail += struct.pack(">I", tbs_crc32(payload + tail))
    small_image_sha = hashlib.sha256(payload + tail).hexdigest()
    wrong_sha = "0" * 64
    small_img = "/tmp/qemu-small.img"
    bad_img = "/tmp/qemu-bad.img"
    shipped_img = "/tmp/qemu-shipped.img"
    encoded_tail = base64.b64encode(tail).decode()
    shipped_tail = base64.b64encode(image[-160:]).decode()
    shipped_sha = hashlib.sha256(image).hexdigest()
    bad_bounds_tail = build_tail(257, 256, len(payload) - 256, tbs_crc32(payload), len(payload))
    bad_bounds_tail += struct.pack(">I", tbs_crc32(payload + bad_bounds_tail))
    bad_bounds_tail = base64.b64encode(bad_bounds_tail).decode()
    return [
        # The MTD character device returns EACCES when MTD_WRITEABLE is clear.
        *[(f"mtd{index} ({partition}) is read-only and rejects writable open",
           f"""grep -Eq '^mtd{index}: .* "{partition}"$' /proc/mtd && """
           f'test "$(( $(cat /sys/class/mtd/mtd{index}/flags) & 0x400 ))" -eq 0 && '
           f"( : > /dev/mtd{index} ) 2>&1 | grep 'Permission denied'")
          for index, partition in ((0, "boot"), (3, "data"))],
        ("sysupgrade verifies the packed image reconstructed from flash",
         f"cat /dev/mtd1 /dev/mtd2 > {shipped_img} && "
         f"printf %s {shipped_tail} | base64 -d >> {shipped_img} && "
         f"{verifier} --sha256 {shipped_sha} {shipped_img}; "
         f"result=$?; rm -f {shipped_img}; exit \"$result\""),
        ("sysupgrade verifies valid TBS metadata and CRCs without SHA-256",
         f"dd if=/dev/zero bs={len(payload)} count=1 of={small_img} status=none && "
         f"printf %s {encoded_tail} | base64 -d >> {small_img} && {verifier} {small_img}"),
        ("sysupgrade rejects corrupt payload CRC",
         f"cp {small_img} {bad_img} && "
         f"printf '\\001' | dd bs=1 count=1 conv=notrunc of={bad_img} status=none && "
         f"{verifier} {bad_img} 2>&1 | grep 'payload TBS CRC32 mismatch'"),
        ("sysupgrade rejects corrupt file CRC",
         f"cp {small_img} {bad_img} && "
         f"printf '\\001' | dd bs=1 seek={len(payload) + 156} count=1 conv=notrunc "
         f"of={bad_img} status=none && {verifier} {bad_img} 2>&1 | grep 'file TBS CRC32 mismatch'"),
        ("sysupgrade rejects incorrect SHA-256",
         f"{verifier} --sha256 {wrong_sha} {small_img} 2>&1 | grep 'SHA-256 mismatch'"),
        ("sysupgrade rejects an oversized image",
         f"dd if=/dev/zero of={bad_img} bs=1 seek={DATA_START_HARD - BOOT_SIZE + 160} "
         f"count=1 status=none && {verifier} {bad_img} 2>&1 | grep 'outside the firmware partition limits'"),
        ("sysupgrade rejects overlapping kernel and rootfs bounds",
         f"dd if={small_img} of={bad_img} bs={len(payload)} count=1 status=none && "
         f"printf %s {bad_bounds_tail} | base64 -d >> {bad_img} && "
         f"{verifier} {bad_img} 2>&1 | grep 'invalid kernel or rootfs bounds'"),
        ("sysupgrade blocks flashing with protected boot metadata",
         f"sysupgrade {small_img} 2>&1 | grep 'flashing is disabled'"),
        ("anonymous firmware POST returns 401",
         f"{firmware_post(small_image_sha, authenticated=False)} | grep '401 Unauthorized'"),
        ("authenticated firmware POST requires SHA-256",
         f"{firmware_post('')} | grep '400 Bad Request'"),
        ("authenticated firmware POST rejects incorrect SHA-256",
         f"{firmware_post(wrong_sha)} > /tmp/qemu-upgrade && "
         "grep '400 Bad Request' /tmp/qemu-upgrade && grep 'SHA-256 mismatch' /tmp/qemu-upgrade"),
        ("authenticated binary upload verifies and removes its temporary image",
         f"{firmware_post(small_image_sha)} > /tmp/qemu-upgrade; cat /tmp/qemu-upgrade && "
         "grep '200 OK' /tmp/qemu-upgrade && grep 'Firmware image verified' /tmp/qemu-upgrade && "
         """{ set -- /tmp/router-cfg/upgrade.??????; test ! -e "$1"; }"""),
        ("authenticated firmware POST verifies the full packed image in 32 MiB",
         firmware_post(shipped_sha, length=str(len(image)),
                       body=f"cat /dev/mtd1 /dev/mtd2; printf %s {shipped_tail} | base64 -d")
         + " > /tmp/qemu-upgrade; cat /tmp/qemu-upgrade && grep '200 OK' /tmp/qemu-upgrade && "
         "grep 'Firmware image verified' /tmp/qemu-upgrade"),
    ]


def flash_mtdparts(flash):
    """Recover the packer's partition sizes from its aligned, padded SquashFS."""
    if flash.stat().st_size != FLASH_SIZE:
        raise ValueError(f"{flash} must be exactly 8 MiB")
    image = flash.read_bytes()
    candidates = []
    for offset in range(BOOT_SIZE + 256, DATA_START_HARD, 256):
        if image[offset:offset + 4] != b"hsqs":
            continue
        compression, _, _, _, major, minor = struct.unpack_from("<6H", image, offset + 20)
        used, = struct.unpack_from("<Q", image, offset + 40)
        size = (used + 4095) & ~4095
        if (compression, major, minor) != (1, 4, 0):
            continue
        if (96 <= used <= MAX_ROOTFS_SLOT and size <= MAX_ROOTFS_SLOT
                and offset + size < DATA_START_HARD
                and image[offset + used:offset + size] == bytes(size - used)):
            candidates.append((offset - BOOT_SIZE, size))
    if len(candidates) != 1:
        raise ValueError("Could not uniquely identify the packed SquashFS partition")
    kernel, rootfs = candidates[0]
    return f"mtdparts=rtl8676_spiflash:{BOOT_SIZE}(boot),{kernel}(kernel),{rootfs}(rootfs),-(data)"


class SerialConsole:
    def __init__(self, process):
        self.process = process
        self.pending = b""
        self.tail = b""
        self.sequence = 0
        self.selector = selectors.DefaultSelector()
        self.selector.register(process.stdout, selectors.EVENT_READ)

    def until(self, pattern, timeout):
        deadline = time.monotonic() + timeout
        while True:
            match = pattern.search(self.pending)
            if match:
                self.pending = self.pending[match.end():]
                return match
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not self.selector.select(remaining):
                raise TimeoutError(f"Timed out waiting for {pattern.pattern!r}")
            chunk = os.read(self.process.stdout.fileno(), 65536)
            if not chunk:
                raise RuntimeError("QEMU closed its serial console")
            self.tail = (self.tail + chunk)[-12000:]
            self.pending = (self.pending + chunk)[-65536:]

    def send(self, command):
        self.process.stdin.write(command.encode() + b"\n")
        self.process.stdin.flush()

    def check(self, name, command, validate_output=None, *, timeout):
        self.sequence += 1
        suffix = f"{self.sequence}__"
        # Split the marker in the input so the console's echoed command cannot match it.
        self.send(f"( {command} ); printf '\\n%s%s=%s\\n' __QEMU_CHECK_ {suffix} \"$?\"")
        pattern = re.compile(rb"(?:^|\n)__QEMU_CHECK_" + suffix.encode() + rb"=([0-9]+)\r?\n")
        result = self.until(pattern, timeout).group(1) == b"0"
        if result and validate_output:
            result = validate_output(self.tail)
        print(f"{'PASS' if result else 'FAIL'} {name}", flush=True)
        return result


def verify(console, boot_timeout, timeout, image):
    console.until(re.compile(rb"(?:^|\n)=== MODERN_FW_BRINGUP_READY ===\r?\n"), boot_timeout)
    # The boot marker precedes a few rcS diagnostics. Wait for the serial shell too.
    console.until(re.compile(rb"(?:^|\n)[^\r\n]* # "), timeout)

    # The emulated board starts with no hardware entropy. Credit a fresh host
    # seed in guest tmpfs so Dropbear can finish initializing its SSH session.
    seed = base64.b64encode(os.urandom(32)).decode()
    seed_rng = ("umask 077; mkdir -p /tmp/qemu-seed && "
                f"printf %s '{seed}' | busybox base64 -d > /tmp/qemu-seed/seed.credit && "
                "busybox seedrng -d /tmp/qemu-seed && rm -rf /tmp/qemu-seed")
    apply_form = ("MODE=uplink5g_ap2g&AP_SSID=&AP2G_SSID=&UPLINK_SSID=&VLAN_TV_ENABLE=1"
                  "&VLAN_TV_ID=20&WG_ENABLE=0&AP2G_PSK=QemuTestPass")
    apply_headers = "--header='X-Router-Request: apply'"
    scan_headers = "--header='X-Router-Request: scan'"
    apply_request = cgi_request("apply", cookie=COOKIE, post=apply_form,
                                headers=apply_headers, out="/tmp/qemu-apply")
    dns_off = cgi_request("apply", cookie=COOKIE, post="ADBLOCK_ENABLE=0&DNS_FORCE=0",
                          headers=apply_headers)
    dns_on = cgi_request("apply", cookie=COOKIE, post="ADBLOCK_ENABLE=1&DNS_FORCE=1",
                         headers=apply_headers)
    invalid_dns = cgi_request("apply", cookie=COOKIE, post="DNS_FORCE=2",
                              headers=apply_headers)
    # Use the baked profile but keep the peer endpoint inside the guest.
    wg_on = cgi_request("apply", cookie=COOKIE, headers=apply_headers,
                        post="WG_ENABLE=1&WG_PEER_ENDPOINT=127.0.0.1%3A51820")
    wg_off = cgi_request("apply", cookie=COOKIE, headers=apply_headers, post="WG_ENABLE=0")
    login_ok = cgi_request("login", post="username=admin&password=admin")
    login_bad = cgi_request("login", post="username=admin&password=wrong")
    status = cgi_request("status", cookie=COOKIE, out="/tmp/qemu-status")
    stats = cgi_request("stats", cookie=COOKIE, out="/tmp/qemu-stats")
    adblock_headers = "--header='X-Router-Request: adblock-update'"
    list_url = "http%3A%2F%2F127.0.0.1%3A8081%2F"
    update_adblock = cgi_request("adblock-update", cookie=COOKIE,
                                 post=f"url={list_url}list.txt", headers=adblock_headers)
    invalid_adblock = cgi_request("adblock-update", cookie=COOKIE,
                                  post="url=https%3A%2F%2Fexample.invalid%2Flist",
                                  headers=adblock_headers)
    redirect_adblock = cgi_request("adblock-update", cookie=COOKIE,
                                   post=f"url={list_url}redirect", headers=adblock_headers)
    mixed_adblock = cgi_request("adblock-update", cookie=COOKIE,
                                post=f"url={list_url}mixed.txt", headers=adblock_headers)
    oversized_adblock = cgi_request("adblock-update", cookie=COOKIE,
                                    post=f"url={list_url}large.txt", headers=adblock_headers)
    scan = cgi_request("scan?band=5g", cookie=COOKIE, post="", headers=scan_headers)
    logout = cgi_request("logout", cookie=COOKIE, post="")
    malformed_cookie = cgi_request("status", cookie="--header='Cookie: sid=../router-cfg/router.conf'")
    invalid_pmk = cgi_request("apply", cookie=COOKIE, post="AP_PSK=" + "z" * 64,
                              headers=apply_headers)
    checks = [
        ("Dropbear SSH banner",
         f"( {seed_rng} ) && "
         "( { printf 'SSH-2.0-qemu-check\r\n'; sleep 2; } | "
         "timeout 8 nc -n -w 3 127.0.0.1 22 | grep '^SSH-2[.]0-dropbear' )"),
        ("Dropbear uses public-key-only login and SquashFS preserves key ownership and modes",
         """set -- $(pidof dropbear); test "$#" -gt 0 && """
         """for pid do tr '\\000' '\\n' < "/proc/$pid/cmdline" | grep -Fx -- -s && """
         """break; done && test "$(stat -c '%u:%g:%a' /root/.ssh)" = 0:0:700 && """
         """test "$(stat -c '%u:%g:%a' /root/.ssh/authorized_keys)" = 0:0:600 && """
         """grep -Eq '^ssh-(rsa|ed25519) [A-Za-z0-9+/]+={0,2}( .*)?$' /root/.ssh/authorized_keys"""),
        ("httpd serves the login page",
         f"{BUSYBOX_WGET} -qO /tmp/qemu-index {BASE_URL}/ && "
         """grep -q 'action="/cgi-bin/login"' /tmp/qemu-index && """
         "grep -q 'Sign Out' /tmp/qemu-index"),
        ("httpd UID/GID 1000 with no effective capabilities",
         "set -- $(pidof httpd); [ \"$#\" -gt 0 ] && "
         "for pid do awk '"
         r'/^Uid:|^Gid:/ { if ($2!=1000 || $3!=1000 || $4!=1000 || $5!=1000) exit 1; ids++ } '
         r'/^Groups:/ { if (NF!=2 || $2!=1000) exit 1; groups++ } '
         r'/^CapEff:/ { if ($2 !~ /^0+$/) exit 1; caps++ } '
         r'END { if (ids!=2 || groups!=1 || caps!=1) exit 1 }'
         """' "/proc/$pid/status" || exit 1; done"""),
        ("baked defaults and tmpfs config ownership",
         """test "$(stat -c '%u:%g:%a' /tmp/router-cfg)" = 1000:1000:750 && """
         """test "$(stat -c '%u:%g:%a' /tmp/router-cfg/router.conf)" = 1000:1000:640 && """
         """test "$(stat -c '%u:%g:%a' /tmp/webui-sessions)" = 1000:1000:700 && """
         """grep -E '^AP_PSK="[a-f0-9]{64}"$' /etc/router.conf >/dev/null"""),
        ("WARP defaults are populated with the tunnel disabled and restricted to the TV VLAN",
         """test "$(stat -c '%u:%g:%a' /etc/router.conf)" = 0:0:600 && """
         """grep -Fx 'WG_ENABLE="0"' /etc/router.conf && """
         """grep -Fx 'WG_VLAN_ONLY="1"' /etc/router.conf && """
         """grep -Fx 'WG_ADDR="172.16.0.2/32"' /etc/router.conf && """
         """grep -Fx 'WG_PEER_ENDPOINT="engage.cloudflareclient.com:2408"' /etc/router.conf && """
         """grep -Eq '^WG_PRIVKEY="[A-Za-z0-9+/]{43}="$' /etc/router.conf && """
         """grep -Eq '^WG_PEER_PUBKEY="[A-Za-z0-9+/]{43}="$' /etc/router.conf && """
         "test ! -e /sys/class/net/wg0"),
        *[(f"anonymous {endpoint} returns 401",
           f"{cgi_request(endpoint, post=post, headers=headers)} 2>&1 | grep '401 Unauthorized'")
          for endpoint, post, headers in (
              ("status", None, ""), ("stats", None, ""), ("apply", apply_form, apply_headers),
              ("scan", "", scan_headers), ("adblock-update", "url=" + list_url, adblock_headers))],
        ("malformed session cookie returns 401", f"{malformed_cookie} 2>&1 | grep '401 Unauthorized'"),
        ("invalid login returns 401", f"{login_bad} 2>&1 | grep '401 Unauthorized'"),
        ("valid login returns 200 and a protected session cookie",
         f"{login_ok} > /tmp/qemu-login 2>&1 && "
         "grep -q '200 OK' /tmp/qemu-login && "
         r"""sed -n 's/^[[:space:]]*Set-Cookie: sid=\([0-9a-f]\{32\}\); Path=\/; HttpOnly; SameSite=Strict[[:space:]]*$/\1/p' """
         "/tmp/qemu-login > /tmp/qemu-sid && "
         """test "$(stat -c '%u:%g:%a' "/tmp/webui-sessions/$(cat /tmp/qemu-sid)")" = 1000:1000:600"""),
        ("authenticated status returns 200 without secrets",
         f"{status} 2>&1 | grep '200 OK' && "
         "grep -q -- '--- INTERFACES ---' /tmp/qemu-status && "
         "! grep -Eq '(_PSK|WG_PRIVKEY)=' /tmp/qemu-status"),
        ("authenticated stats returns JSON with br0 counters, uptime and memory",
         f"{stats} > /tmp/qemu-stats-headers 2>&1 && "
         "grep -i 'Content-Type: application/json' /tmp/qemu-stats-headers && "
         "cat /tmp/qemu-stats", valid_stats),
        ("apply rejects an invalid DNS switch",
         f"{invalid_dns} 2>&1 | grep '400 Bad Request'"),
        ("apply rejects a malformed 64-character PMK",
         f"{invalid_pmk} 2>&1 | grep '400 Bad Request'"),
        # The emulated 5 GHz uplink is absent. Disable radio operations for
        # the successful apply while preserving the production defaults in flash.
        ("authenticated apply writes as cfguser and completes via router-applyd",
         f"{apply_request} 2>&1 && "
         "grep 'Finished with status 0' /tmp/qemu-apply && "
         """test "$(stat -c '%u:%g:%a' /tmp/router-cfg/router.conf)" = 1000:1000:640 && """
         """grep -Fx 'UPLINK_SSID=""' /tmp/router-cfg/router.conf && """
         """grep -Fx 'AP2G_PSK="QemuTestPass"' /tmp/router-cfg/router.conf && """
         """test "$(head -n 1 /tmp/router-cfg/apply.out)" = 0 && """
         "test ! -e /tmp/router-cfg/apply.req"),
        ("authenticated scan reaches the root worker",
         f"{scan} > /tmp/qemu-scan-http 2>&1; "
         "grep -Eq '200 OK|503 Service Unavailable' /tmp/qemu-scan-http && "
         """test "$(stat -c '%u:%g:%a' /tmp/router-cfg/scan.out)" = 1000:1000:600 && """
         "test ! -e /tmp/router-cfg/scan.req"),
        ("br0 MAC and eth0 forwarding state",
         'test "$(cat /sys/class/net/br0/address)" = "$(cat /sys/class/net/eth0/address)" && '
         'test "$(cat /sys/class/net/br0/addr_assign_type)" = 3 && '
         'test "$(cat /sys/class/net/br0/brif/eth0/state)" = 3 && '
         r"ip -4 addr show dev br0 | grep 'inet 192\.168\.1\.1/24 ' && "
         r"! ip -4 addr show dev eth0 | grep -q 'inet 192\.168\.1\.1/24 '"),
        ("eth0.20 VLAN",
         "grep -Eq 'VID: *20' /proc/net/vlan/eth0.20 && "
         r"ip -4 addr show dev eth0.20 | grep 'inet 192\.168\.20\.1/24 '"),
        ("dnsmasq DHCP/DNS",
         "busybox pidof dnsmasq && grep -Fx interface=br0 /tmp/dnsmasq.conf && "
         "grep -Fx interface=eth0.20 /tmp/dnsmasq.conf && "
         "grep -q ':0043 ' /proc/net/udp && grep -q ':0035 ' /proc/net/udp"),
        ("dnsmasq loads the baked blocklist and resolves a blocked ad domain as NXDOMAIN",
         """test "$(stat -c '%u:%g:%a' /tmp/router-cfg/adblock.conf)" = 1000:1000:640 && """
         """test "$(stat -c '%u:%g:%a' /tmp/router-private/adblock.conf)" = 0:0:600 && """
         "grep -Fx conf-file=/tmp/router-private/adblock.conf /tmp/dnsmasq.conf && "
         "grep -Fx address=/doubleclick.net/ /tmp/router-private/adblock.conf && "
         "busybox timeout 5 busybox nslookup -type=A doubleclick.net 192.168.20.1 2>&1 | grep NXDOMAIN"),
        ("nftables filter, VLAN isolation and NAT",
         "nft list table inet dsl_router > /tmp/qemu-nft && "
         "grep -q 'hook input' /tmp/qemu-nft && grep -q 'hook forward' /tmp/qemu-nft && "
         "grep -q 'hook postrouting' /tmp/qemu-nft && "
         """grep -q 'iifname "eth0.20" oifname "br0" drop' /tmp/qemu-nft && """
         """grep -q 'oifname "wg0" masquerade' /tmp/qemu-nft && """
         'test "$(cat /proc/sys/net/ipv4/ip_forward)" = 1'),
        ("TV VLAN forward chain drops UDP and TCP ports 53 and 853",
         "nft list chain inet dsl_router forward > /tmp/qemu-forward && "
         """grep -F 'iifname "eth0.20" udp dport { 53, 853 } drop' /tmp/qemu-forward && """
         """grep -F 'iifname "eth0.20" tcp dport { 53, 853 } drop' /tmp/qemu-forward"""),
        ("DNS toggles remove and restore the include and TV VLAN forward rules",
         f"{dns_off} 2>&1 && ! grep -q '^conf-file=' /tmp/dnsmasq.conf && "
         "nft list chain inet dsl_router forward > /tmp/qemu-forward && "
         "! grep -q 853 /tmp/qemu-forward && "
         f"{dns_on} 2>&1 && grep -Fx conf-file=/tmp/router-private/adblock.conf /tmp/dnsmasq.conf && "
         "nft list chain inet dsl_router forward | grep -F 'tcp dport { 53, 853 } drop'"),
        ("authenticated blocklist update rejects unsupported URLs",
         f"{invalid_adblock} 2>&1 | grep '400 Bad Request'"),
        ("blocklist update rejects HTTP redirects",
         "mkdir -p /tmp/qemu-list/redirect && "
         "busybox httpd -u cfguser -p 127.0.0.1:8081 -h /tmp/qemu-list && "
         f"{redirect_adblock} 2>&1 | grep '502 Bad Gateway'"),
        ("blocklist update reloads DNS without recreating the TV VLAN",
         """printf '%s\\n' 'address=/qemu-ad.invalid/' '0.0.0.0 Qemu-Hosts.invalid # comment' """
         """'conf-file=/tmp/qemu-bogus' 'address=/bad.invalid/1.2.3.4' """
         """'address=/bad.invalid/#' > /tmp/qemu-list/list.txt && """
         """awk 'BEGIN { for(i=1;i<=5001;i++) print "0.0.0.0 bulk-" i ".invalid" }' """
         ">> /tmp/qemu-list/list.txt && chmod 644 /tmp/qemu-list/list.txt && "
         "vlan=$(cat /sys/class/net/eth0.20/ifindex) && "
         f"{update_adblock} 2>&1 && "
         """test "$(cat /sys/class/net/eth0.20/ifindex)" = "$vlan" && """
         "busybox timeout 5 busybox nslookup -type=A qemu-hosts.invalid 192.168.20.1 2>&1 | grep NXDOMAIN"),
        ("blocklist parser filters directives and caps the sanitized list at 5000",
         """test "$(wc -l < /tmp/router-cfg/adblock.conf)" = 5000 && """
         """test "$(sha256sum /tmp/router-cfg/adblock.conf | cut -d' ' -f1)" = """
         """"$(sha256sum /tmp/router-private/adblock.conf | cut -d' ' -f1)" && """
         """grep -Fx address=/qemu-ad.invalid/ /tmp/router-cfg/adblock.conf && """
         """grep -Fx address=/qemu-hosts.invalid/ /tmp/router-cfg/adblock.conf && """
         """! grep -Eq 'conf-file|bad[.]invalid|bulk-4999' /tmp/router-cfg/adblock.conf"""),
        ("mixed blocklist emits only the valid rule in the root-owned include",
         """printf '%s\\n' 'dhcp-script=/tmp/pwn' 'server=/evil/1.2.3.4' """
         """'$(touch /tmp/pwn)' 'address=/good.example/' > /tmp/qemu-list/mixed.txt && """
         "chmod 644 /tmp/qemu-list/mixed.txt && "
         f"{mixed_adblock} 2>&1 && "
         """test "$(stat -c '%u:%g:%a' /tmp/router-private/adblock.conf)" = 0:0:600 && """
         """printf '%s\\n' 'address=/good.example/' | busybox cmp - /tmp/router-private/adblock.conf && """
         "test ! -e /tmp/pwn"),
        ("blocklist downloads over 512 KiB are rejected and the active list is preserved",
         """printf '%s\\n' 'address=/too-big.invalid/' > /tmp/qemu-list/large.txt && """
         "dd if=/dev/zero bs=65536 count=8 status=none >> /tmp/qemu-list/large.txt && "
         "chmod 644 /tmp/qemu-list/large.txt && "
         f"{oversized_adblock} 2>&1 | grep '502 Bad Gateway' && "
         """printf '%s\\n' 'address=/good.example/' | busybox cmp - /tmp/router-private/adblock.conf"""),
        ("fq_codel module and default qdisc",
         'test -d /sys/module/sch_fq_codel && '
         'test "$(cat /proc/sys/net/core/default_qdisc)" = fq_codel'),
        ("wireguard.ko load and interface creation",
         "test -f /lib/modules/wireguard.ko && "
         "for mod in libchacha libpoly1305 libchacha20poly1305 libcurve25519 ip_tunnel "
         "udp_tunnel ip6_udp_tunnel wireguard; do "
         '[ -d "/sys/module/$mod" ] || insmod "/lib/modules/$mod.ko" || exit 1; done && '
         'test -d /sys/module/wireguard && ip link add wgqemu type wireguard && '
         'wg show interfaces | grep -w wgqemu && ip link del wgqemu'),
        ("WireGuard apply brings up the baked profile with MTU 1280",
         f"{wg_on} 2>&1 && "
         """test "$(cat /sys/class/net/wg0/mtu)" = 1280 && """
         "ip link show dev wg0 | grep -Eq '<[^>]*UP' && "
         "ip -4 addr show dev wg0 | grep -F 'inet 172.16.0.2/32 ' && "
         "ip -4 route show table 66 | grep -F 'default dev wg0'"),
        ("WireGuard marks TV VLAN traffic for the tunnel and toggles off cleanly",
         "nft list chain inet dsl_router prerouting | "
         """grep -E 'iifname "eth0[.]20".*meta mark set 0x0*66' && """
         f"{wg_off} 2>&1 && test ! -e /sys/class/net/wg0"),
        ("root worker treats config substitutions as data and replaces output safely",
         "cp /tmp/router-cfg/router.conf /tmp/qemu-saved-conf && "
         "printf '%s\n' intact > /tmp/qemu-root-canary && "
         r"""printf '%s\n' 'MODE="$(touch /tmp/qemu-root-injected)"' > /tmp/qemu-invalid-conf && """
         "chmod 644 /tmp/qemu-invalid-conf && "
         """setuidgid cfguser sh -c 'cat /tmp/qemu-invalid-conf > /tmp/router-cfg/router.conf && """
         "rm -f /tmp/router-cfg/apply.out && "
         "ln -s /tmp/qemu-root-canary /tmp/router-cfg/apply.out && "
         "touch /tmp/router-cfg/apply.req' && "
         "for attempt in 1 2 3 4 5; do test -e /tmp/router-cfg/apply.req || break; sleep 1; done && "
         "cat /tmp/qemu-saved-conf > /tmp/router-cfg/router.conf && "
         "test ! -L /tmp/router-cfg/apply.out && test ! -e /tmp/qemu-root-injected && "
         """grep -Fx intact /tmp/qemu-root-canary && test "$(head -n 1 /tmp/router-cfg/apply.out)" = 2"""),
        *firmware_checks(image),
        ("logout clears the cookie and invalidates the session",
         f"{logout} 2>&1 | grep -Ei 'Set-Cookie: sid=;.*Max-Age=0' && "
         f"{status} 2>&1 | grep '401 Unauthorized'"),
    ]
    results = [console.check(*check, timeout=timeout) for check in checks]
    print(f"{sum(results)}/{len(results)} checks passed", flush=True)
    return all(results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--flash", type=Path, default=MODERN_FW / "qemu_test" / FLASH_NAME)
    parser.add_argument("--image", type=Path, default=MODERN_FW / "build/dsl2750u-linux7.3.6-v24.img",
                        help="Packed TBS image corresponding to --flash")
    parser.add_argument("--vmlinux", type=Path, default=MODERN_FW / "build/kernel-7.3.6/vmlinux")
    parser.add_argument("--boot-timeout", type=float, default=120, help="Boot deadline in seconds")
    parser.add_argument("--timeout", type=float, default=60, help="Per-check deadline in seconds")
    args = parser.parse_args()

    console = None
    try:
        mtdparts = flash_mtdparts(args.flash)
        kernel = args.vmlinux.resolve(strict=True)
        image = args.image.read_bytes()
        # The RTL8676 machine opens this fixed filename in its working directory.
        # Boot a copy so any guest flash writes stay in the temporary QEMU directory.
        with tempfile.TemporaryDirectory(prefix="dsl2750u-qemu-") as workdir:
            shutil.copyfile(args.flash, Path(workdir) / FLASH_NAME)
            command = [
                str(QEMU), "-M", "rtl8676", "-cpu", "RLX5281-strict",
                "-m", "32M", "-nographic", "-no-reboot", "-kernel", str(kernel),
                "-append", f"console=ttyS0,115200 mem=32M root=31:2 {mtdparts}",
            ]
            with subprocess.Popen(command, cwd=workdir, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as process:
                console = SerialConsole(process)
                try:
                    if verify(console, args.boot_timeout, args.timeout, image):
                        return 0
                finally:
                    console.selector.close()
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
    except (OSError, ValueError, RuntimeError) as error:
        print(f"FAIL {error}", file=sys.stderr)
    if console:
        print(console.tail.decode(errors="replace"), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
