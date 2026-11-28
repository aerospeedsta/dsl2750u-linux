#!/usr/bin/env python3
"""Strict big-endian MIPS-I (RLX5281) ELF instruction auditor.

Rejects MIPS-II+ instructions that trap on the D-Link DSL-2750U RLX5281 CPU:
  - LL (0x30), SC (0x38), LL/SC 64-bit, SYNC (in userspace)
  - SPECIAL2 (0x1c: MUL/MADD/CLZ/CLO), SPECIAL3 (0x1f: RDHWR/EXT/INS/SEB/SEH)
  - Branch-likely opcodes (BEQL/BNEL/BLEZL/BGTZL: 0x14..0x17)
  - Floating-point COP1 (0x11, 0x31, 0x35, 0x39, 0x3d)
  - MOVN/MOVZ (SPECIAL fn 0x0a/0x0b)
"""
import struct
import sys

FORBIDDEN_OPCODES = {
    0x11: "COP1/FPU",
    0x14: "BEQL",
    0x15: "BNEL",
    0x16: "BLEZL",
    0x17: "BGTZL",
    0x1c: "SPECIAL2(MUL/CLZ)",
    0x31: "LWC1",
    0x35: "LDC1",
    0x39: "SWC1",
    0x3d: "SDC1",
}

def audit_elf(role: str, path: str) -> int:
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"\x7fELF" or data[4] != 1 or data[5] != 2:
        print(f"ISA_AUDIT_ERROR: {path}: expected ELF32 big-endian (MIPS-EB)", file=sys.stderr)
        return 2
    e_machine = struct.unpack(">H", data[18:20])[0]
    if e_machine != 8:
        print(f"ISA_AUDIT_ERROR: {path}: expected EM_MIPS (8), got {e_machine}", file=sys.stderr)
        return 2
    e_shoff, = struct.unpack(">I", data[32:36])
    e_shentsize, e_shnum, e_shstrndx = struct.unpack(">HHH", data[46:52])
    shstr_off = e_shoff + e_shstrndx * e_shentsize
    shstr_file_off, shstr_size = struct.unpack(">II", data[shstr_off + 16:shstr_off + 24])
    shstr = data[shstr_file_off:shstr_file_off + shstr_size]

    total_words = 0
    rejected = 0
    sync_cnt = 0
    emul_ll = 0
    emul_sc = 0
    emul_rdhwr = 0
    for idx in range(e_shnum):
        off = e_shoff + idx * e_shentsize
        sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size = struct.unpack(">IIIIII", data[off:off + 24])
        if sh_type != 1 or not (sh_flags & 0x4):  # SHT_PROGBITS & SHF_EXECINSTR
            continue
        name = shstr[sh_name:shstr.find(b"\x00", sh_name)].decode("ascii", "replace")
        sec = data[sh_offset:sh_offset + sh_size]
        for pos in range(0, len(sec) - 3, 4):
            word, = struct.unpack(">I", sec[pos:pos + 4])
            total_words += 1
            op = (word >> 26) & 0x3f
            if op in FORBIDDEN_OPCODES:
                if rejected < 10:
                    print(f"REJECT {path} {name}+0x{pos:x} (0x{sh_addr+pos:08x}): 0x{word:08x} {FORBIDDEN_OPCODES[op]}", file=sys.stderr)
                rejected += 1
            elif op == 0x30:  # LL
                if role == "user":
                    emul_ll += 1
                else:
                    if rejected < 10:
                        print(f"REJECT {path} {name}+0x{pos:x} (0x{sh_addr+pos:08x}): 0x{word:08x} LL", file=sys.stderr)
                    rejected += 1
            elif op == 0x38:  # SC
                if role == "user":
                    emul_sc += 1
                else:
                    if rejected < 10:
                        print(f"REJECT {path} {name}+0x{pos:x} (0x{sh_addr+pos:08x}): 0x{word:08x} SC", file=sys.stderr)
                    rejected += 1
            elif op == 0x1f:  # SPECIAL3
                if role == "user" and (word & 0xffe0ffff) == 0x7c00e83b:
                    emul_rdhwr += 1
                else:
                    if rejected < 10:
                        print(f"REJECT {path} {name}+0x{pos:x} (0x{sh_addr+pos:08x}): 0x{word:08x} SPECIAL3(RDHWR/EXT/SEB)", file=sys.stderr)
                    rejected += 1
            elif op == 0:
                fn = word & 0x3f
                if fn == 0x0f:  # SYNC
                    sync_cnt += 1
                elif fn in (0x0a, 0x0b):  # MOVZ / MOVN
                    if rejected < 10:
                        print(f"REJECT {path} {name}+0x{pos:x}: 0x{word:08x} MOVZ/MOVN", file=sys.stderr)
                    rejected += 1
    print(f"ISA_AUDIT {role} {path}: words={total_words} sync={sync_cnt} emul_ll={emul_ll} emul_sc={emul_sc} emul_rdhwr={emul_rdhwr} rejected={rejected}")
    return 0 if rejected == 0 else 1

if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] not in ("kernel", "user"):
        print("Usage: isa-audit.py <kernel|user> <elf> [elf ...]", file=sys.stderr)
        sys.exit(2)
    role = sys.argv[1]
    rc = 0
    for p in sys.argv[2:]:
        rc |= audit_elf(role, p)
    sys.exit(rc)
