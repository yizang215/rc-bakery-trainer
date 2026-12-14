"""反汇编 GameAssembly.dll 里某个 RVA 的函数（PE 文件偏移 -> VA 换算自动处理）。

用法:
    python tools/disas.py 0xFD6E60 0x120            # 反汇编 0x120 字节
    python tools/disas.py 0xFD6E60 0x120 --rva2 0xFD6830
"""
from __future__ import annotations

import struct
import sys

from capstone import Cs, CS_ARCH_X86, CS_MODE_64

DLL = (r"D:\steam\steamapps\common\Reverse Collapse Code Name Bakery\windows"
       r"\GameAssembly.dll")


def pe_sections(d):
    e_lfanew = struct.unpack_from("<I", d, 0x3C)[0]
    assert d[e_lfanew:e_lfanew + 4] == b"PE\0\0"
    coff = e_lfanew + 4
    nsec, = struct.unpack_from("<H", d, coff + 2)
    opt_size, = struct.unpack_from("<H", d, coff + 16)
    opt = coff + 20
    magic, = struct.unpack_from("<H", d, opt)
    image_base = struct.unpack_from("<Q", d, opt + 24)[0] if magic == 0x20B else \
        struct.unpack_from("<I", d, opt + 28)[0]
    sec = opt + opt_size
    out = []
    for i in range(nsec):
        b = sec + i * 40
        name = d[b:b + 8].rstrip(b"\0").decode("ascii", "replace")
        vsize, vaddr, rawsize, rawptr = struct.unpack_from("<IIII", d, b + 8)
        out.append((name, vaddr, vsize, rawptr, rawsize))
    return image_base, out


def rva_to_off(secs, rva):
    for name, vaddr, vsize, rawptr, rawsize in secs:
        if vaddr <= rva < vaddr + max(vsize, rawsize):
            return rawptr + (rva - vaddr)
    return None


def main(argv):
    d = open(DLL, "rb").read()
    base, secs = pe_sections(d)
    print(f"imagebase=0x{base:X} sections={len(secs)}")
    rva = int(argv[0], 0)
    n = int(argv[1], 0) if len(argv) > 1 else 0x100
    off = rva_to_off(secs, rva)
    if off is None:
        raise SystemExit("RVA 不在任何节内")
    code = d[off:off + n]
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = False
    print(f"--- RVA 0x{rva:X} (file 0x{off:X}) VA 0x{base + rva:X} ---")
    for ins in md.disasm(code, base + rva):
        print(f"  0x{ins.address - base:08X}  {ins.mnemonic:8s} {ins.op_str}")


if __name__ == "__main__":
    main(sys.argv[1:])
