#!/usr/bin/env bash
# Stage 2: Build ALL static MIPS-I userspace binaries & fetch upstream Wi-Fi firmware blobs.
set -euo pipefail

ROOT_DIR="${ROOT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
# shellcheck source=../versions.env
. "$ROOT_DIR/versions.env"

BUILD_DIR="${BUILD_DIR:-$ROOT_DIR/build}"
DL_DIR="${DL_DIR:-$ROOT_DIR/downloads}"
TOOLCHAIN_DIR="${TOOLCHAIN_DIR:-$ROOT_DIR/toolchain}"
JOBS="${JOBS:-$(nproc)}"

US_BUILD="$BUILD_DIR/userspace"
SYS_STAGE="$US_BUILD/staging"
STAGE="$BUILD_DIR/rootfs"
mkdir -p "$DL_DIR" "$US_BUILD" "$SYS_STAGE/lib/pkgconfig" "$SYS_STAGE/include" \
  "$STAGE/bin" "$STAGE/sbin" "$STAGE/usr/bin" "$STAGE/usr/sbin" \
  "$STAGE/lib/firmware/rtlwifi" "$STAGE/lib/firmware/rtw88"

if [ -n "${MUSL_CC:-}" ]; then
  CC="$MUSL_CC"
elif [ -x "$TOOLCHAIN_DIR/bin/mips-linux-muslsf-gcc" ]; then
  CC="$TOOLCHAIN_DIR/bin/mips-linux-muslsf-gcc"
else
  echo "ERROR: No MIPS-I musl compiler found. Run ./build.sh --toolchain or set MUSL_CC." >&2
  exit 1
fi
AR="${CC%gcc}ar"
RANLIB="${CC%gcc}ranlib"
STRIP="${CC%gcc}strip"
CFLAGS="-march=mips1 -msoft-float -EB -Os -static"

verify_download() {
  local f="$1"
  case "$f" in
    *.tar.xz)  xz -t "$f" >/dev/null 2>&1 ;;
    *.tar.bz2) bzip2 -t "$f" >/dev/null 2>&1 ;;
    *.tar.gz)  gzip -t "$f" >/dev/null 2>&1 ;;
    *)         [ -s "$f" ] ;;
  esac
}

fetch() {
  local url="$1" file="$DL_DIR/$2" fallback="${3:-}"
  if [ -f "$file" ] && ! verify_download "$file"; then
    echo "[userspace] Cached $2 is corrupt; re-downloading ..."
    rm -f "$file"
  fi
  if [ ! -f "$file" ]; then
    echo "[userspace] Downloading $2 ..."
    if curl -fsSL --connect-timeout 20 --max-time 120 --retry 2 --retry-delay 3 "$url" -o "$file.tmp" && verify_download "$file.tmp"; then
      mv "$file.tmp" "$file"
    elif [ -n "$fallback" ]; then
      echo "[userspace] Primary failed for $2; trying fallback mirror ..."
      rm -f "$file.tmp"
      curl -fsSL --connect-timeout 20 --max-time 120 --retry 2 --retry-delay 3 "$fallback" -o "$file.tmp" && verify_download "$file.tmp" && mv "$file.tmp" "$file"
    else
      rm -f "$file.tmp"
      return 1
    fi
  fi
}

echo "[userspace] Fetching upstream tarballs ..."
fetch "https://busybox.net/downloads/busybox-${BUSYBOX_VER}.tar.bz2" "busybox-${BUSYBOX_VER}.tar.bz2" "https://sources.buildroot.net/busybox/busybox-${BUSYBOX_VER}.tar.bz2"
fetch "https://matt.ucc.asn.au/dropbear/releases/dropbear-${DROPBEAR_VER}.tar.bz2" "dropbear-${DROPBEAR_VER}.tar.bz2" "https://sources.buildroot.net/dropbear/dropbear-${DROPBEAR_VER}.tar.bz2"
fetch "https://thekelleys.org.uk/dnsmasq/dnsmasq-${DNSMASQ_VER}.tar.xz" "dnsmasq-${DNSMASQ_VER}.tar.xz" "https://sources.buildroot.net/dnsmasq/dnsmasq-${DNSMASQ_VER}.tar.xz"
fetch "https://sources.buildroot.net/wireguard-tools/wireguard-tools-${WIREGUARD_TOOLS_VER}.tar.xz" "wireguard-tools-${WIREGUARD_TOOLS_VER}.tar.xz" "https://git.zx2c4.com/wireguard-tools/snapshot/wireguard-tools-${WIREGUARD_TOOLS_VER}.tar.xz"
fetch "https://github.com/openwrt/libnl-tiny/archive/refs/heads/master.tar.gz" "libnl-tiny.tar.gz"
fetch "https://w1.fi/releases/hostapd-${HOSTAPD_VER}.tar.gz" "hostapd-${HOSTAPD_VER}.tar.gz" "https://sources.buildroot.net/hostapd/hostapd-${HOSTAPD_VER}.tar.gz"
fetch "https://w1.fi/releases/wpa_supplicant-${WPA_SUPPLICANT_VER}.tar.gz" "wpa_supplicant-${WPA_SUPPLICANT_VER}.tar.gz" "https://sources.buildroot.net/wpa_supplicant/wpa_supplicant-${WPA_SUPPLICANT_VER}.tar.gz"
fetch "https://www.netfilter.org/projects/libmnl/files/libmnl-${LIBMNL_VER}.tar.bz2" "libmnl-${LIBMNL_VER}.tar.bz2" "https://sources.buildroot.net/libmnl/libmnl-${LIBMNL_VER}.tar.bz2"
fetch "https://www.netfilter.org/projects/libnftnl/files/libnftnl-${LIBNFTNL_VER}.tar.xz" "libnftnl-${LIBNFTNL_VER}.tar.xz" "https://sources.buildroot.net/libnftnl/libnftnl-${LIBNFTNL_VER}.tar.xz"
fetch "https://www.netfilter.org/projects/nftables/files/nftables-${NFTABLES_VER}.tar.xz" "nftables-${NFTABLES_VER}.tar.xz" "https://sources.buildroot.net/nftables/nftables-${NFTABLES_VER}.tar.xz"

# 1. BusyBox
if [ ! -x "$STAGE/bin/busybox" ]; then
  echo "[userspace] Building BusyBox ${BUSYBOX_VER} ..."
  rm -rf "$US_BUILD/busybox-${BUSYBOX_VER}"
  tar -xjf "$DL_DIR/busybox-${BUSYBOX_VER}.tar.bz2" -C "$US_BUILD"
  make -C "$US_BUILD/busybox-${BUSYBOX_VER}" ARCH=mips defconfig
  sed -i \
    -e 's/^# CONFIG_STATIC is not set/CONFIG_STATIC=y/' \
    -e 's/^CONFIG_TC=y/# CONFIG_TC is not set/' \
    -e 's/^CONFIG_SHA1_HWACCEL=y/# CONFIG_SHA1_HWACCEL is not set/' \
    -e 's/^CONFIG_SHA256_HWACCEL=y/# CONFIG_SHA256_HWACCEL is not set/' \
    "$US_BUILD/busybox-${BUSYBOX_VER}/.config"
  make -C "$US_BUILD/busybox-${BUSYBOX_VER}" -j"$JOBS" ARCH=mips CROSS_COMPILE="${CC%gcc}" CFLAGS="$CFLAGS" LDFLAGS="-static"
  make -C "$US_BUILD/busybox-${BUSYBOX_VER}" ARCH=mips CROSS_COMPILE="${CC%gcc}" CONFIG_PREFIX="$STAGE" install
  "$STRIP" "$STAGE/bin/busybox"
fi

echo "[userspace] Building tiny C helpers (insmod, rmmod, sysupgrade) ..."
rm -f "$STAGE/sbin/insmod" "$STAGE/sbin/rmmod"
"$CC" $CFLAGS -o "$STAGE/sbin/insmod" "$ROOT_DIR/tools/insmod.c"
"$CC" $CFLAGS -o "$STAGE/sbin/rmmod" "$ROOT_DIR/tools/rmmod.c"
"$CC" $CFLAGS -o "$STAGE/usr/sbin/sysupgrade" "$ROOT_DIR/tools/sysupgrade.c"
"$STRIP" "$STAGE/sbin/insmod" "$STAGE/sbin/rmmod" "$STAGE/usr/sbin/sysupgrade"

# 2. Dropbear (key-only SSH server)
if [ ! -x "$STAGE/usr/sbin/dropbear" ]; then
  echo "[userspace] Building Dropbear ${DROPBEAR_VER} ..."
  rm -rf "$US_BUILD/dropbear-${DROPBEAR_VER}"
  tar -xjf "$DL_DIR/dropbear-${DROPBEAR_VER}.tar.bz2" -C "$US_BUILD"
  (cd "$US_BUILD/dropbear-${DROPBEAR_VER}" && \
    CC="$CC" CFLAGS="$CFLAGS" LDFLAGS="-static" \
    ./configure --host=mips-linux-musl --disable-zlib --disable-lastlog --disable-utmp --disable-utmpx --disable-wtmp --disable-wtmpx --disable-loginfunc --disable-harden && \
    make -j"$JOBS" PROGRAMS="dropbear dropbearkey" STATIC=1)
  cp "$US_BUILD/dropbear-${DROPBEAR_VER}/dropbear" "$STAGE/usr/sbin/dropbear"
  cp "$US_BUILD/dropbear-${DROPBEAR_VER}/dropbearkey" "$STAGE/usr/bin/dropbearkey"
  "$STRIP" "$STAGE/usr/sbin/dropbear" "$STAGE/usr/bin/dropbearkey"
fi

# 3. dnsmasq
if [ ! -x "$STAGE/usr/sbin/dnsmasq" ]; then
  echo "[userspace] Building dnsmasq ${DNSMASQ_VER} ..."
  rm -rf "$US_BUILD/dnsmasq-${DNSMASQ_VER}"
  tar -xJf "$DL_DIR/dnsmasq-${DNSMASQ_VER}.tar.xz" -C "$US_BUILD"
  make -C "$US_BUILD/dnsmasq-${DNSMASQ_VER}" -j"$JOBS" CC="$CC" \
    CFLAGS="$CFLAGS" COPTS="-DNO_DHCP6 -DNO_TFTP -DNO_SCRIPT -DNO_AUTH -DNO_IPSET -DNO_LOOP -DNO_INOTIFY" LDFLAGS="-static"
  cp "$US_BUILD/dnsmasq-${DNSMASQ_VER}/src/dnsmasq" "$STAGE/usr/sbin/dnsmasq"
  "$STRIP" "$STAGE/usr/sbin/dnsmasq"
fi

# 4. wireguard-tools
if [ ! -x "$STAGE/usr/bin/wg" ]; then
  echo "[userspace] Building wireguard-tools ${WIREGUARD_TOOLS_VER} ..."
  rm -rf "$US_BUILD/wireguard-tools-${WIREGUARD_TOOLS_VER}"
  tar -xJf "$DL_DIR/wireguard-tools-${WIREGUARD_TOOLS_VER}.tar.xz" -C "$US_BUILD"
  CFLAGS="$CFLAGS" LDFLAGS="-static" \
    make -C "$US_BUILD/wireguard-tools-${WIREGUARD_TOOLS_VER}/src" -j"$JOBS" CC="$CC" PLATFORM=linux wg
  cp "$US_BUILD/wireguard-tools-${WIREGUARD_TOOLS_VER}/src/wg" "$STAGE/usr/bin/wg"
  "$STRIP" "$STAGE/usr/bin/wg"
fi

# 5. libnl-tiny (static) -> wifi_scan, hostapd, wpa_supplicant
if [ ! -f "$SYS_STAGE/lib/libnl-tiny.a" ]; then
  echo "[userspace] Building static libnl-tiny ..."
  rm -rf "$US_BUILD/libnl-tiny-master"
  tar -xzf "$DL_DIR/libnl-tiny.tar.gz" -C "$US_BUILD"
  (cd "$US_BUILD/libnl-tiny-master" && \
    for f in nl.c handlers.c msg.c attr.c cache.c cache_mngt.c object.c socket.c error.c genl.c genl_family.c genl_ctrl.c genl_mngt.c unl.c; do
      [ -f "$f" ] && "$CC" -march=mips1 -msoft-float -EB -Os -Iinclude -c "$f" -o "${f%.c}.o"
    done && \
    "$AR" rcs "$SYS_STAGE/lib/libnl-tiny.a" ./*.o && "$RANLIB" "$SYS_STAGE/lib/libnl-tiny.a" && \
    cp -a include/* "$SYS_STAGE/include/")
  cat > "$SYS_STAGE/lib/pkgconfig/libnl-tiny.pc" <<EOF
prefix=$SYS_STAGE
libdir=\${prefix}/lib
includedir=\${prefix}/include
Name: libnl-tiny
Version: 2.0
Libs: -L\${libdir} -lnl-tiny
Cflags: -I\${includedir}
EOF
fi

echo "[userspace] Building wifi_scan ..."
"$CC" $CFLAGS -I"$SYS_STAGE/include" "$ROOT_DIR/tools/wifi_scan.c" -L"$SYS_STAGE/lib" -lnl-tiny -o "$STAGE/usr/sbin/wifi_scan"
"$STRIP" "$STAGE/usr/sbin/wifi_scan"

# 6. hostapd
if [ ! -x "$STAGE/usr/sbin/hostapd" ]; then
  echo "[userspace] Building hostapd ${HOSTAPD_VER} ..."
  rm -rf "$US_BUILD/hostapd-${HOSTAPD_VER}"
  tar -xzf "$DL_DIR/hostapd-${HOSTAPD_VER}.tar.gz" -C "$US_BUILD"
  cat > "$US_BUILD/hostapd-${HOSTAPD_VER}/hostapd/.config" <<'EOF'
CONFIG_DRIVER_NL80211=y
CONFIG_LIBNL_TINY=y
CONFIG_CTRL_IFACE=y
CONFIG_TLS=internal
CONFIG_INTERNAL_LIBTOMMATH=y
CONFIG_INTERNAL_LIBTOMMATH_FAST=y
CONFIG_CRYPTO=internal
CONFIG_IEEE80211N=y
CONFIG_IEEE80211AC=y
CONFIG_NO_RADIUS=y
CONFIG_NO_ACCOUNTING=y
CONFIG_NO_DUMP_STATE=y
EOF
  PKG_CONFIG_PATH="$SYS_STAGE/lib/pkgconfig" \
    make -C "$US_BUILD/hostapd-${HOSTAPD_VER}/hostapd" -j"$JOBS" \
    CC="$CC" EXTRA_CFLAGS="-march=mips1 -msoft-float -EB -Os -D_GNU_SOURCE -I$SYS_STAGE/include" \
    LDFLAGS="-static -L$SYS_STAGE/lib" LIBS="-lnl-tiny" hostapd
  cp "$US_BUILD/hostapd-${HOSTAPD_VER}/hostapd/hostapd" "$STAGE/usr/sbin/hostapd"
  "$STRIP" "$STAGE/usr/sbin/hostapd"
fi

# 7. wpa_supplicant
if [ ! -x "$STAGE/usr/sbin/wpa_supplicant" ]; then
  echo "[userspace] Building wpa_supplicant ${WPA_SUPPLICANT_VER} ..."
  rm -rf "$US_BUILD/wpa_supplicant-${WPA_SUPPLICANT_VER}"
  tar -xzf "$DL_DIR/wpa_supplicant-${WPA_SUPPLICANT_VER}.tar.gz" -C "$US_BUILD"
  cat > "$US_BUILD/wpa_supplicant-${WPA_SUPPLICANT_VER}/wpa_supplicant/.config" <<'EOF'
CONFIG_DRIVER_NL80211=y
CONFIG_LIBNL_TINY=y
CONFIG_CTRL_IFACE=y
CONFIG_CTRL_IFACE_UNIX=y
CONFIG_BACKEND=file
CONFIG_L2_PACKET=linux
CONFIG_TLS=internal
CONFIG_INTERNAL_LIBTOMMATH=y
CONFIG_INTERNAL_LIBTOMMATH_FAST=y
CONFIG_CRYPTO=internal
CONFIG_IEEE80211N=y
CONFIG_IEEE80211AC=y
CONFIG_NO_VLAN=y
CONFIG_NO_ROAMING=y
CONFIG_NO_STDOUT_DEBUG=y
CONFIG_NO_CONFIG_WRITE=y
EOF
  PKG_CONFIG_PATH="$SYS_STAGE/lib/pkgconfig" \
    make -C "$US_BUILD/wpa_supplicant-${WPA_SUPPLICANT_VER}/wpa_supplicant" -j"$JOBS" \
    CC="$CC" EXTRA_CFLAGS="-march=mips1 -msoft-float -EB -Os -D_GNU_SOURCE -I$SYS_STAGE/include" \
    LDFLAGS="-static -L$SYS_STAGE/lib" LIBS="-lnl-tiny" wpa_supplicant
  cp "$US_BUILD/wpa_supplicant-${WPA_SUPPLICANT_VER}/wpa_supplicant/wpa_supplicant" "$STAGE/usr/sbin/wpa_supplicant"
  "$STRIP" "$STAGE/usr/sbin/wpa_supplicant"
fi

# 8. libmnl + libnftnl + nftables (static)
if [ ! -x "$STAGE/usr/sbin/nft" ]; then
  echo "[userspace] Building libmnl ${LIBMNL_VER}, libnftnl ${LIBNFTNL_VER}, nftables ${NFTABLES_VER} ..."
  rm -rf "$US_BUILD/libmnl-${LIBMNL_VER}" "$US_BUILD/libnftnl-${LIBNFTNL_VER}" "$US_BUILD/nftables-${NFTABLES_VER}"
  tar -xjf "$DL_DIR/libmnl-${LIBMNL_VER}.tar.bz2" -C "$US_BUILD"
  (cd "$US_BUILD/libmnl-${LIBMNL_VER}" && \
    CC="$CC" AR="$AR" RANLIB="$RANLIB" CFLAGS="-march=mips1 -msoft-float -EB -Os" \
    ./configure --host=mips-linux-musl --prefix="$SYS_STAGE" --enable-static --disable-shared && \
    make -j"$JOBS" && make install)

  tar -xJf "$DL_DIR/libnftnl-${LIBNFTNL_VER}.tar.xz" -C "$US_BUILD"
  (cd "$US_BUILD/libnftnl-${LIBNFTNL_VER}" && \
    PKG_CONFIG_PATH="$SYS_STAGE/lib/pkgconfig" CC="$CC" AR="$AR" RANLIB="$RANLIB" \
    CFLAGS="-march=mips1 -msoft-float -EB -Os -I$SYS_STAGE/include" LDFLAGS="-L$SYS_STAGE/lib" \
    ./configure --host=mips-linux-musl --prefix="$SYS_STAGE" --enable-static --disable-shared && \
    make -j"$JOBS" && make install)

  tar -xJf "$DL_DIR/nftables-${NFTABLES_VER}.tar.xz" -C "$US_BUILD"
  (cd "$US_BUILD/nftables-${NFTABLES_VER}" && \
    PKG_CONFIG_PATH="$SYS_STAGE/lib/pkgconfig" CC="$CC" AR="$AR" RANLIB="$RANLIB" \
    CFLAGS="-march=mips1 -msoft-float -EB -Os -I$SYS_STAGE/include" LDFLAGS="-static -L$SYS_STAGE/lib" \
    ./configure --host=mips-linux-musl --prefix=/usr --enable-static --disable-shared \
      --without-cli --disable-python --disable-man-doc --with-mini-gmp --without-xtables --without-json && \
    make -j"$JOBS" LDFLAGS="-all-static -L$SYS_STAGE/lib" && \
    cp src/nft "$STAGE/usr/sbin/nft")
  "$STRIP" "$STAGE/usr/sbin/nft"
fi

# 9. Upstream Wi-Fi firmware blobs + regulatory.db (redistributable from kernel.org)
echo "[userspace] Fetching upstream Wi-Fi firmware blobs (rtl8192ee, rtw8821a, regulatory.db) ..."
fetch "https://git.kernel.org/pub/scm/linux/kernel/git/firmware/linux-firmware.git/plain/rtlwifi/rtl8192eu_nic.bin" "rtl8192eefw.bin" "https://gitlab.com/kernel-firmware/linux-firmware/-/raw/main/rtlwifi/rtl8192eu_nic.bin"
fetch "https://git.kernel.org/pub/scm/linux/kernel/git/firmware/linux-firmware.git/plain/rtw88/rtw8821a_fw.bin" "rtw8821a_fw.bin" "https://gitlab.com/kernel-firmware/linux-firmware/-/raw/main/rtw88/rtw8821a_fw.bin"
fetch "https://git.kernel.org/pub/scm/linux/kernel/git/sforshee/wireless-regdb.git/plain/regulatory.db" "regulatory.db"
fetch "https://git.kernel.org/pub/scm/linux/kernel/git/sforshee/wireless-regdb.git/plain/regulatory.db.p7s" "regulatory.db.p7s"
cp "$DL_DIR/rtl8192eefw.bin" "$STAGE/lib/firmware/rtlwifi/rtl8192eefw.bin"
cp "$DL_DIR/rtw8821a_fw.bin" "$STAGE/lib/firmware/rtw88/rtw8821a_fw.bin"
cp "$DL_DIR/regulatory.db" "$DL_DIR/regulatory.db.p7s" "$STAGE/lib/firmware/"

echo "[userspace] Auditing ALL userspace ELF binaries for strict MIPS-I compliance ..."
python3 "$ROOT_DIR/tools/isa-audit.py" user \
  "$STAGE/bin/busybox" "$STAGE/sbin/insmod" "$STAGE/sbin/rmmod" \
  "$STAGE/usr/sbin/sysupgrade" "$STAGE/usr/sbin/dropbear" "$STAGE/usr/bin/dropbearkey" \
  "$STAGE/usr/sbin/dnsmasq" "$STAGE/usr/bin/wg" "$STAGE/usr/sbin/wifi_scan" \
  "$STAGE/usr/sbin/hostapd" "$STAGE/usr/sbin/wpa_supplicant" "$STAGE/usr/sbin/nft"

echo "[userspace] All userspace binaries built & ISA-audited (rejected=0)."
