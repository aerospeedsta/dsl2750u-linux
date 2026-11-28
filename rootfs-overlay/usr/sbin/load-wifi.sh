#!/bin/sh
export PATH=/sbin:/bin:/usr/sbin:/usr/bin
for m in rfkill.ko cfg80211.ko libarc4.ko mac80211.ko rtlwifi.ko rtl_pci.ko btcoexist.ko rtl8192ee.ko; do
    if [ -f "/lib/modules/$m" ]; then
        echo "Loading $m..."
        /sbin/insmod "/lib/modules/$m" || echo "WARN: insmod $m failed"
    fi
done
ls -la /sys/class/ieee80211 2>/dev/null || true
