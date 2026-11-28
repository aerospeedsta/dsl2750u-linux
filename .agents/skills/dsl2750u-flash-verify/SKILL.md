---
name: dsl2750u-flash-verify
description: Safely flash D-Link DSL-2750U firmware via HTTP recovery and live-verify wired LAN4 WAN (wan0), dual-band Wi-Fi, VLAN 20, Smart-TV adblock, WireGuard, and hardened Web UI/SSH.
---

# DSL-2750U Flashing & Live Hardware Verification Skill

Use this skill when flashing a verified `.img` onto physical hardware or diagnosing live networking, Wi-Fi, USB, or Web UI issues on `192.168.1.1`.

## 1. Safe HTTP Recovery Flashing (NEVER use `force_upgrade`)
1. Put router in HTTP recovery (power off, hold Reset, power on ~10s; `ping 192.168.1.1` shows `ttl=255`).
2. Confirm recovery page and upload:
   ```bash
   curl -sS --max-time 5 http://192.168.1.1/ | grep -q "Firmware Upgrade" && \
   curl -sS -i --max-time 180 -F "filename=@build/dsl2750u-linux7.3.6-<ver>.img" http://192.168.1.1/
   ```
3. Wait **~95 seconds** for 5.6 MiB SPI NOR erase/write + auto-reboot.

## 2. Live Verification Checklist
```bash
# 1. LAN ping + Web UI login latency
ping -c 2 -W 2 192.168.1.1
curl -sS -i -H "X-Router-Request: login" -d "username=admin&password=admin" http://192.168.1.1/cgi-bin/login

# 2. Key-only SSH + interfaces/routes/services
ssh -o BatchMode=yes root@192.168.1.1 'ip addr show | grep -E "^[0-9]+:|inet "; ip route; brctl show; ps'

# 3. Smart-TV Adblock DNS check
dig +short @192.168.1.1 youtube.com A
dig @192.168.1.1 doubleclick.net A | grep -E "status:|ANSWER:"
```

## 3. Common Hardware Diagnostics
- **Host `r8169` RX wedge after router reboot**:
  ```bash
  sudo modprobe -r r8169 && sleep 1 && sudo modprobe r8169 && sleep 2 && \
  nmcli con up "Wired connection 1" && sudo ethtool -A enp8s0 rx off tx off 2>/dev/null
  ```
- **Switch port mapping (`chip 0x6333`)**: Physical LAN4 = port 0 (`wan0`), LAN1 = port 2 (`eth0`).
- **AC600 (`2357:011e`) cold-boot `offset=0x5` latch**: Hardware 5V POR ramp quirk on the DSL-2750U USB port; unplug for 10–15s and hotplug back in (`router-applyd` auto-detects `wlan1`).
- **2.4 GHz `rtl8192ee` throughput**: If local Wi-Fi ping to clients spikes >150 ms, check whether `ieee80211n=1` is stalling big-endian HT A-MPDU rate control on `wlan0`.
