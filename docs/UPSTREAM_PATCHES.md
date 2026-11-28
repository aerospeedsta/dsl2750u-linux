# Linux 7.3.6 real-silicon fixes for the D-Link DSL-2750U

Target: D-Link DSL-2750U, SoC RTL8676S, CPU RLX5281 (big-endian MIPS-I, no LL/SC, no FPU), 32 MiB RAM, 8 MiB SPI NOR. The onboard radio is an RTL8192EE on the SoC's PCIe port. The SoC IRQ domain uses `handle_level_irq` for every routed line, including PCIe hwirq 14 (`pcibios_map_irq()` returns `rtl_irq(14)`).

These notes describe the changes in this tree relative to the stock `rtl8192ee` / `rtlwifi` pattern (HIMR unmasked before `irq_enabled`, `((u16 *)val)[0]` for `HW_VAR_BASIC_RATE`, a `u32` store through `u8 rate_mask[7]`, no `REG_DRVERLYINT` / `REG_BCNDMATIM` program, no beacon-descriptor OWN clear). Register addresses below are the macros in `rtl8192ee/reg.h`.

Suggested split for submission:

| Change | Where it belongs |
|---|---|
| 25 MHz crystal program | Board quirk only. Do not change the 40 MHz default for every RTL8192EE. |
| AP-mode IRQ, beacon, rate, and endian fixes | `rtlwifi` / `rtl8192ee`. They are not specific to this SoC beyond level-triggered INTx and big-endian MIPS-I. |
| USB endian flags | RTL8676 platform code. The USB MAC is little-endian. |
| Switch `VCR0`, `EnUkVIDtoCPU`, MTU | RTL8676 platform code. |

## 1. Onboard RTL8192EE, 25 MHz crystal

File: `drivers/net/wireless/realtek/rtlwifi/rtl8192ee/hw.c`, `_rtl92ee_init_mac()`.

`REG_AFE_CTRL4` is `0x0078`. `REG_AFE_CTRL2` is `0x0028`. `REG_AFE_XTAL_CTRL` is `0x0024`.

The stock 40 MHz mask sequence still runs before power-on: `REG_AFE_CTRL2 &= 0xfb`, `REG_AFE_CTRL4 &= 0xfffffc7f`, then `REG_AFE_CTRL2 &= 0xbf`, `REG_AFE_CTRL4 &= 0xffdfffff`. `RTL8192E_NIC_ENABLE_FLOW` runs next. Only after that flow returns success does the 25 MHz program run:

1. `REG_AFE_XTAL_CTRL |= 0x01`
2. `rtl_write_word(REG_AFE_CTRL4, 0x002a)` (`0x78 = 0x002a`)
3. `rtl_write_byte(REG_AFE_CTRL2, 0x05)` (`0x28 = 0x05`)
4. Read `REG_AFE_CTRL4`, clear `BIT(21)`, write the dword back (`0x78 &= ~BIT(21)`)

Writing `0x28 = 0x05` before `RTL8192E_NIC_ENABLE_FLOW` hangs a cold boot on this board. The 25 MHz values must stay after the power-on flow. This board's crystal is 25 MHz, so a module parameter or board quirk is the upstream shape. A blanket replacement of the 40 MHz path would break 40 MHz cards.

The same file forces Bluetooth coexistence off in `rtl92ee_read_bt_coexist_info_from_hwpg()` (`btcoexist = 0`). This PCB has no Bluetooth. That assignment is board policy, not a generic `rtl8192ee` fix.

Userspace loads the module with `ips=0` (`usr/sbin/router-apply`, `load_mod()`). That is not part of the kernel patch.

## 2. `rtlwifi` AP-mode fixes

### 2.1 `rtl92ee_enable_interrupt()` and level-triggered IRQ 14

`_rtl_pci_interrupt()` in `drivers/net/wireless/realtek/rtlwifi/pci.c` returns `IRQ_HANDLED` when `rtlpci->irq_enabled == 0` and does not read or write `ISR`. On a level-triggered line that is already asserted, that return leaves the line high. The CPU takes the IRQ again immediately.

Stock `rtl92ee_enable_interrupt()` writes `REG_HIMR` and `REG_HIMRE` and only then sets `irq_enabled`. Unmasking the hardware can raise IRQ 14 before the flag store is visible, which is the storm.

The fix publishes the flag first, with a compiler barrier so the store is not moved after the MMIO:

```c
rtlpci->irq_enabled = true;
barrier();
rtl_write_dword(rtlpriv, REG_HIMR, rtlpci->irq_mask[0] & 0xFFFFFFFF);
rtl_write_dword(rtlpriv, REG_HIMRE, rtlpci->irq_mask[1] & 0xFFFFFFFF);
```

`rtl92ee_disable_interrupt()` still masks `REG_HIMR` / `REG_HIMRE` with `IMR_DISABLED` before clearing `irq_enabled`.

Two ack-path changes stop a pending bit from holding the same level line:

- `rtl92ee_interrupt_recognized()` reads `ISR` and `REG_HISRE`, writes each raw value back (write-1-to-clear of every bit that was set), then applies `irq_mask[]` in software. Stock code wrote back only the masked subset, so an unmasked pending bit stayed set.
- `rtl92ee_update_interrupt_mask()` takes `irq_th_lock` and, when adding mask bits, writes those bits to `ISR` before `disable_interrupt()` / `enable_interrupt()`. AP beacon enable uses `RTL_IBSS_INT_MASKS` (`IMR_BCNDMAINT0 | IMR_TBDOK | IMR_TBDER`).

`_rtl_pci_interrupt()` treats the interrupt as spurious only when both `inta` and `intb` are zero, or when `inta == 0xffffffff` (device gone). Stock code bailed on `!inta` or `inta == 0xffff`, which dropped `intb` status and any `inta` whose low 16 bits were clear.

### 2.2 `REG_DRVERLYINT` and `REG_BCNDMATIM`

`rtl92ee_set_beacon_related_registers()` programs the beacon DMA timing registers and does not wrap the sequence in `rtl92ee_disable_interrupt()`:

| Register | Address | Value |
|---|---|---|
| `REG_DRVERLYINT` | `0x0558` | `0x05` |
| `REG_BCNDMATIM` | `0x0559` | `0x02` |

`REG_ATIMWND` stays `2`, `REG_BCNTCFG` stays `0x660f`, both RX TSF offsets stay `0x18`, register `0x606` stays `0x30`, `REG_BCN_MAX_ERR` is `0xff`, and `REG_BCN_CTRL` still gets `BIT(3)`. `RTL_IMR_BCNINT` is `IMR_BCNDMAINT0`.

### 2.3 Big-endian `HW_VAR_BASIC_RATE`

`mac->basic_rates` is a `u32` (`wifi.h`). `rtl_op_add_interface()` and `rtl_op_bss_info_changed()` pass `(u8 *)&mac->basic_rates` or `(u8 *)&basic_rates` with a local `u32`. On a 2.4 GHz AP/IBSS/mesh the value written is `0xfff`; on 5 GHz it is `0xff0`.

Stock code did `u16 b_rate_cfg = ((u16 *)val)[0]`. On big-endian that load is the high halfword of the `u32`, which is zero, so `REG_RRSR` is programmed from an empty rate set.

`rtl92ee_set_hw_reg()` loads the `u32` and narrows the value:

```c
u16 b_rate_cfg = (u16)(*(u32 *)val);
```

The numeric low 16 bits are endian-independent. The rest of the case is unchanged: mask with `0x15f`, OR `0x01`, OR `0xd`, clear `BIT(1)`, then write the two bytes to `REG_RRSR` and `REG_RRSR + 1`.

Sibling chips in this tree (`rtl8192ce`, `rtl8188ee`, `rtl8723be`, and others) still use `((u16 *)val)[0]`. The cast fix is applied only in `rtl8192ee/hw.c`. The pointer must address an aligned `u32`. Every current caller does.

### 2.4 MIPS-I AdES in `rtl92ee_update_hal_rate_mask()`

The function keeps `u8 rate_mask[7]`. Stock code stored a word through that array:

```c
*(u32 *)&rate_mask = (ratr_bitmap & 0x0fffffff) | (ratr_index << 28);
```

`rate_mask` has 1-byte alignment. MIPS-I has no hardware unaligned load/store. A kernel `sw` to an address that is not a multiple of 4 raises an Address Error on Store (AdES).

The word store is gone. The H2C buffer is filled only with byte stores, then passed to `rtl92ee_fill_h2c_cmd(..., H2C_92E_RA_MASK, 7, rate_mask)`:

| Index | Value |
|---|---|
| 0 | `macid` (`sta->aid + 1` in AP/IBSS, else 0) |
| 1 | `ratr_index`, with `0x80` if short GI is selected |
| 2 | `curtxbw_40mhz \| ((!update_bw) << 3)` |
| 3..6 | `ratr_bitmap` bytes, least significant byte first |

The byte stores that follow the old word store in stock code already overwrite bytes 0..3. The word store was dead as well as illegal on this CPU.

### 2.5 Clear OWN on `BEACON_QUEUE` descriptor 0

`set_tx_buff_desc_own()` is bit 31 of TX buffer descriptor dword 0 (`trx.h`). The beacon queue is allocated with two descriptors; the hardware beacon uses index 0.

In `_rtl_pci_interrupt()`, for `RTL_IMR_TBDOK`, `RTL_IMR_TBDER`, and `RTL_IMR_BCNINT`, when `use_new_trx_flow` is set and the beacon `buffer_desc` exists:

```c
rtlpci->tx_ring[BEACON_QUEUE].buffer_desc[0].dword[0] &=
    cpu_to_le32(~BIT(31));
dma_wmb();
```

`cpu_to_le32` matches the little-endian descriptor. The `BCNINT` path then schedules `irq_prepare_bcn_tasklet`, which refills descriptor 0 and sets OWN again through `rtl92ee_set_desc(..., HW_DESC_OWN)` (`set_tx_buff_desc_own(pdesc, 1)`). Leaving OWN set keeps the descriptor with the hardware across beacon interrupts.

## 3. RTL8676S USB 2.0, little-endian EHCI and OHCI

File: `arch/mips/rtl8676/usb.c`.

The host is little-endian. This kernel is `CONFIG_CPU_BIG_ENDIAN=y` and builds `CONFIG_USB_EHCI_BIG_ENDIAN_MMIO`, `CONFIG_USB_EHCI_BIG_ENDIAN_DESC`, `CONFIG_USB_OHCI_BIG_ENDIAN_MMIO`, and `CONFIG_USB_OHCI_BIG_ENDIAN_DESC`, so the platform flags select the accessor at runtime. Both platform datas force the little-endian path:

```c
static struct usb_ohci_pdata rtl_ohci_pdata = {
    .big_endian_mmio = 0,
    .big_endian_desc = 0,
};
static struct usb_ehci_pdata rtl_ehci_pdata = {
    .big_endian_mmio = 0,
    .big_endian_desc = 0,
};
```

`ehci-platform` / `ohci-platform` set the big-endian quirk only when the matching pdata field is non-zero. With these zeros, MMIO uses `readl` / `writel` and descriptors use `cpu_to_le32`.

Registration, after `rtl_usb_phy_init()`:

| Controller | Platform name | MMIO | Size | IRQ |
|---|---|---|---|---|
| EHCI | `ehci-platform` id 0 | `0x18021000` | `0xf000` | `rtl_irq(10)`, shared |
| OHCI | `ohci-platform` id 0 | `0x18020000` | `0x1000` | `rtl_irq(10)`, shared |

DMA mask is 32-bit. EHCI is registered before OHCI. `arch_initcall`.

## 4. RTL8676S switch: `VCR0 = 0`, `EnUkVIDtoCPU`, MTU 1522

File: `arch/mips/rtl8676/ethernet.c`. Switch base `SW` is `0x1b800000`. CPU NIC base is `0x18010000`.

`program_switch()`:

- Writes `0` to `SW + 0x4a00` (`VCR0`). The comment records this as disabling the VLAN ingress filter on all ports.
- Sets every port PVID to `LAN_VID` (8) at `SW + 0x4a08`, `0x4a0c`, `0x4a10`, and `0x4a14`.
- ORs `BIT(15)` into `SWTCR0` (`SW + 0x4418`). The comment names that bit `EnUkVIDtoCPU`: unknown 802.1Q VIDs are trapped to the CPU, and this path does not add a switch VLAN row for them at `0xbb060000`.

`program_netif_vlan()` writes netif table entry 0 (`0xbb040000`) with `valid=1`, `vid=8`, and MTU 1522:

```c
netif_words[2] = ((1522U & 7U) << 29) | (7U << 26) | (1U << 5);
netif_words[3] = (1522U >> 3);
```

It also installs the VID 8 membership row. VID 20 is not installed in the switch VLAN table. With `EnUkVIDtoCPU`, a tagged VID 20 frame is delivered to the CPU, and the kernel 802.1Q device is `eth0.20` (see the user guide).

`rtl_probe()` sets `dev->max_mtu = ETH_DATA_LEN + 8` (1508). The switch netif MTU field is 1522. Those are different fields: 1522 is the switch table value, 1508 is the netdevice ceiling (`1500 + 8`).

Port mask `LAN_PORT_MASK` is `0x1f` (ports 0..4). TX packet headers use `cpu_to_be16(LAN_VID)` and `PH_TX_FLAGS`. Descriptor OWN is bit 0 of the big-endian descriptor word (`OWN` is `1U`), which is separate from the RTL8192EE PCIe OWN bit.
