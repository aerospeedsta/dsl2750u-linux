#!/usr/bin/env python3
"""
Strict TBS single-image (.img) packer & verifier for D-Link DSL-2750U (RTL8676S).
Enforces all hardware-verified RAM decompression and 8 MiB SPI flash invariants.
"""
import argparse
import lzma
import os
import struct
import sys

# Hardware-verified constants from physical DSL-2750U (mtd0..mtd3)
FLASH_SIZE = 8 * 1024 * 1024          # 0x800000 (8 MiB)
BOOT_SIZE = 0x030000                  # 196,608 B (mtd0)
MAX_KERNEL_SLOT = 0x1b7900            # 1,800,448 B (stock mtd1)
MAX_ROOTFS_SLOT = 0x4af000            # 4,911,104 B (stock mtd2)
DATA_START_HARD = 0x6a0000            # first non-FF byte in mtd3 (64 KiB aligned)
MAX_TOTAL_PAYLOAD = 0x666900          # mtd1 + mtd2 = 6,711,552 B (strictly < 0x6a0000 - 0x30000)

KERNEL_LOAD_PA = 0x00010000           # 0x80010000 (KERNEL_OFFSET)
KERNEL_TMP_PA  = 0x00600000           # 0x80600000 (KERNEL_TMP_OFFSET)
BOOT_RUNTIME_PA = 0x01c00000          # 0x81c00000 (top 4 MiB bootloader RAM)

BOARD_ID = b"DSL-2750U"
VERSION  = b"R2"
PRODUCT  = b"RTL8676S"
TAIL_VER = b"TBSTLV01"


def _make_crctab():
    tab = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = ((c >> 1) ^ 0xEDB88320) if (c & 1) else (c >> 1)
        tab.append(c)
    return tab


CRCTAB = _make_crctab()


def tbs_crc32(data: bytes) -> int:
    crc = 0
    for b in data:
        crc = ((crc << 8) ^ CRCTAB[((crc >> 24) ^ b) & 0xFF]) & 0xFFFFFFFF
    n = len(data)
    while n:
        crc = ((crc << 8) ^ CRCTAB[((crc >> 24) ^ (n & 0xFF)) & 0xFF]) & 0xFFFFFFFF
        n >>= 8
    return (~crc) & 0xFFFFFFFF


def verify_elf_and_raw(elf_bytes: bytes, raw_bytes: bytes):
    if elf_bytes[:6] != b"\x7fELF\x01\x02":
        sys.exit("FAIL: vmlinux is not big-endian ELF32")
    e_entry, e_phoff = struct.unpack(">II", elf_bytes[24:32])
    e_phentsize, e_phnum = struct.unpack(">HH", elf_bytes[42:46])
    if e_phentsize != 32 or e_phnum == 0:
        sys.exit("FAIL: invalid ELF program headers")

    max_end = KERNEL_LOAD_PA
    for i in range(e_phnum):
        off = e_phoff + i * 32
        p_type, p_offset, p_vaddr, p_paddr, p_filesz, p_memsz = struct.unpack(
            ">IIIIII", elf_bytes[off : off + 24]
        )
        if p_type != 1:  # PT_LOAD
            continue
        pa = p_paddr & 0x1FFFFFFF
        seg_end = pa + p_memsz
        if pa < KERNEL_LOAD_PA:
            sys.exit(f"FAIL: PT_LOAD starts below 0x{KERNEL_LOAD_PA:x}: 0x{pa:x}")
        if seg_end >= KERNEL_TMP_PA:
            over = seg_end - KERNEL_TMP_PA
            sys.exit(
                f"FAIL: Uncompressed kernel+BSS ends at 0x{seg_end:x} >= 0x{KERNEL_TMP_PA:x} "
                f"(overflows bootloader LZMA input buffer by {over} bytes!)"
            )
        if seg_end > max_end:
            max_end = seg_end

    if struct.unpack(">I", raw_bytes[:4])[0] != 0x40086000:
        sys.exit(
            f"FAIL: raw kernel does not start with flat-entry adapter (0x40086000), "
            f"got 0x{struct.unpack('>I', raw_bytes[:4])[0]:08x}"
        )
    if not (0x80010000 < e_entry < 0x80010000 + len(raw_bytes)):
        sys.exit(f"FAIL: ELF entry 0x{e_entry:08x} outside raw kernel image")

    return max_end, e_entry


def compress_tbs_lzma(raw_bytes: bytes) -> bytes:
    # TBS bootloader requires LZMA-alone with lc=3, lp=0, pb=2, dict=8MiB
    # and an explicit 8-byte little-endian uncompressed size in header bytes 5..12.
    filters = [
        {
            "id": lzma.FILTER_LZMA1,
            "preset": 6,
            "dict_size": 1 << 23,
            "lc": 3,
            "lp": 0,
            "pb": 2,
        }
    ]
    comp = bytearray(lzma.compress(raw_bytes, format=lzma.FORMAT_ALONE, filters=filters))
    if bytes(comp[:5]) != b"\x5d\x00\x00\x80\x00":
        sys.exit(f"FAIL: unexpected LZMA properties header {comp[:5].hex()}")
    comp[5:13] = struct.pack("<Q", len(raw_bytes))
    # Verify round-trip decompression
    dec = lzma.decompress(bytes(comp), format=lzma.FORMAT_ALONE)
    if dec != raw_bytes:
        sys.exit("FAIL: LZMA round-trip verification failed")
    return bytes(comp)


def pad_field(b: bytes, length: int) -> bytes:
    if len(b) > length:
        sys.exit(f"FAIL: field {b!r} exceeds {length} bytes")
    return b + b"\x00" * (length - len(b))


def build_tail(kernel_len: int, rootfs_off: int, rootfs_len: int, payload_crc: int, payload_len: int) -> bytes:
    # 160-byte struct image_tail (big-endian)
    head = struct.pack(
        ">14I",
        0,                  # bootloader_len
        0,                  # config_block_offset
        0,                  # config_block_len
        0,                  # first_kernel_offset (relative to payload)
        kernel_len,         # first_kernel_len
        rootfs_off,         # first_rootfs_offset
        rootfs_len,         # first_rootfs_len
        payload_crc,        # first_image_checksum
        0, 0, 0, 0, 0,      # second_* (unused in TYPE_SINGLE_IMG)
        0,                  # boot_img_flag
    )
    mid = (
        pad_field(BOARD_ID, 16)
        + pad_field(VERSION, 32)
        + pad_field(PRODUCT, 32)
        + struct.pack(">II", payload_len, 1)  # image_len, img_type=TYPE_SINGLE_IMG
        + pad_field(TAIL_VER, 12)
    )
    assert len(head) + len(mid) == 156
    return head + mid  # caller appends 4-byte image_checksum


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--elf", required=True)
    ap.add_argument("--raw", required=True)
    ap.add_argument("--rootfs", required=True)
    ap.add_argument("--out-img", required=True)
    ap.add_argument("--out-kernel-lzma", required=True)
    ap.add_argument("--out-qemu-flash", help="Optional 8 MiB flash image for QEMU testing")
    ap.add_argument("--mtd0", help="Real mtd0.A.bin for QEMU 8 MiB flash layout")
    ap.add_argument("--mtd3", help="Real mtd3.A.bin for QEMU 8 MiB flash layout")
    args = ap.parse_args()

    elf_bytes = open(args.elf, "rb").read()
    raw_bytes = open(args.raw, "rb").read()
    rootfs_bytes = open(args.rootfs, "rb").read()

    if rootfs_bytes[:4] != b"hsqs":
        sys.exit(f"FAIL: rootfs does not start with SquashFS magic 'hsqs', got {rootfs_bytes[:4]!r}")

    bss_end_pa, e_entry = verify_elf_and_raw(elf_bytes, raw_bytes)
    kernel_lzma = compress_tbs_lzma(raw_bytes)

    # Align rootfs offset to 256 bytes (matches stock 0x1b7900 alignment)
    rootfs_off = (len(kernel_lzma) + 255) & ~255
    pad_len = rootfs_off - len(kernel_lzma)
    payload = kernel_lzma + (b"\xff" * pad_len) + rootfs_bytes

    # Hard storage checks
    if len(kernel_lzma) > MAX_KERNEL_SLOT:
        sys.exit(f"FAIL: kernel.lzma ({len(kernel_lzma)}) exceeds stock mtd1 ({MAX_KERNEL_SLOT})")
    if len(rootfs_bytes) > MAX_ROOTFS_SLOT:
        sys.exit(f"FAIL: rootfs.sqsh ({len(rootfs_bytes)}) exceeds stock mtd2 ({MAX_ROOTFS_SLOT})")
    if len(payload) > MAX_TOTAL_PAYLOAD:
        sys.exit(f"FAIL: total payload ({len(payload)}) exceeds max ({MAX_TOTAL_PAYLOAD})")
    if BOOT_SIZE + len(payload) > DATA_START_HARD:
        sys.exit(f"FAIL: flash end 0x{BOOT_SIZE + len(payload):x} overlaps mtd3 data at 0x{DATA_START_HARD:x}")
    if KERNEL_TMP_PA + len(payload) >= BOOT_RUNTIME_PA:
        sys.exit(f"FAIL: payload in RAM at 0x{KERNEL_TMP_PA:x} overlaps bootloader runtime")

    payload_crc = tbs_crc32(payload)
    tail_156 = build_tail(len(kernel_lzma), rootfs_off, len(rootfs_bytes), payload_crc, len(payload))
    img_no_crc = payload + tail_156
    file_crc = tbs_crc32(img_no_crc)
    full_img = img_no_crc + struct.pack(">I", file_crc)

    open(args.out_kernel_lzma, "wb").write(kernel_lzma)
    open(args.out_img, "wb").write(full_img)

    # Generate QEMU 8 MiB flash image matching exact physical flash layout
    if args.out_qemu_flash:
        flash = bytearray(b"\xff" * FLASH_SIZE)
        if args.mtd0:
            m0 = open(args.mtd0, "rb").read()
            assert len(m0) == BOOT_SIZE
            flash[0:BOOT_SIZE] = m0
        flash[BOOT_SIZE : BOOT_SIZE + len(payload)] = payload
        if args.mtd3:
            m3 = open(args.mtd3, "rb").read()
            flash[FLASH_SIZE - len(m3) : FLASH_SIZE] = m3
        open(args.out_qemu_flash, "wb").write(flash)

    ram_decomp_margin = KERNEL_TMP_PA - bss_end_pa
    kernel_slot_margin = MAX_KERNEL_SLOT - len(kernel_lzma)
    rootfs_slot_margin = MAX_ROOTFS_SLOT - len(rootfs_bytes)
    flash_data_margin = DATA_START_HARD - (BOOT_SIZE + len(payload))

    print("=== TBS_PACK_OK ===")
    print(f"ELF entry:              0x{e_entry:08x}")
    print(f"Raw kernel bytes:       {len(raw_bytes):,} (0x{len(raw_bytes):x})")
    print(f"Kernel+BSS RAM range:   [0x{KERNEL_LOAD_PA:08x}, 0x{bss_end_pa:08x})  (margin below 0x600000: {ram_decomp_margin:,} B)")
    print(f"Compressed kernel.lzma: {len(kernel_lzma):,} B (margin vs stock mtd1 1,800,448 B: {kernel_slot_margin:,} B)")
    print(f"Rootfs offset in img:   0x{rootfs_off:x} (pad={pad_len} B)")
    print(f"Rootfs SquashFS bytes:  {len(rootfs_bytes):,} B (margin vs stock mtd2 4,911,104 B: {rootfs_slot_margin:,} B)")
    print(f"Total payload bytes:    {len(payload):,} B (flash end 0x{BOOT_SIZE + len(payload):x}, margin before mtd3 data 0x6a0000: {flash_data_margin:,} B)")
    print(f"Output .img bytes:      {len(full_img):,} B")
    print(f"Payload TBS CRC32:      0x{payload_crc:08x}")
    print(f"File TBS CRC32:         0x{file_crc:08x}")
    print(f"Bootloader mtdparts:    mtdparts=rtl8676_spiflash:{BOOT_SIZE}(boot),{rootfs_off}(kernel),{len(rootfs_bytes)}(rootfs),-(data)")


if __name__ == "__main__":
    main()
