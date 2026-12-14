"""交叉引用：找 GameAssembly.dll 里谁调用了某个函数（RVA）。

用 Il2CppDumper 的 script.json（Address = RVA）把调用点映射回方法名。

用法:
    python tools/xref.py 0xB78820              # 谁调用了 get_ownedGP
    python tools/xref.py 0xB5A3F0 0xFD6E60     # 多个目标
"""
from __future__ import annotations

import bisect
import json
import struct
import sys

from capstone import Cs, CS_ARCH_X86, CS_MODE_64

DLL = (r"D:\steam\steamapps\common\Reverse Collapse Code Name Bakery\windows"
       r"\GameAssembly.dll")
SCRIPT = r"D:\Temp\rc-dump2\script.json"


def text_section(d):
    e = struct.unpack_from("<I", d, 0x3C)[0]
    coff = e + 4
    nsec, = struct.unpack_from("<H", d, coff + 2)
    optsize, = struct.unpack_from("<H", d, coff + 16)
    opt = coff + 20
    magic, = struct.unpack_from("<H", d, opt)
    base = struct.unpack_from("<Q", d, opt + 24)[0] if magic == 0x20B else \
        struct.unpack_from("<I", d, opt + 28)[0]
    sec = opt + optsize
    secs = []
    for i in range(nsec):
        b = sec + i * 40
        name = d[b:b + 8].rstrip(b"\0").decode("ascii", "replace")
        vsize, vaddr, rawsize, rawptr = struct.unpack_from("<IIII", d, b + 8)
        secs.append((name, vaddr, vsize, rawptr, rawsize))
    return base, secs


def main(argv):
    if not argv:
        print(__doc__)
        return
    targets = {int(a, 0) for a in argv}
    d = open(DLL, "rb").read()
    base, secs = text_section(d)
    m = json.load(open(SCRIPT, encoding="utf-8"))
    addr2name = {}
    for e in m["ScriptMethod"]:
        addr2name.setdefault(e["Address"], []).append(e["Name"])
    addrs = sorted(addr2name)

    def owner(rva):
        i = bisect.bisect_right(addrs, rva) - 1
        if i < 0:
            return None
        a = addrs[i]
        names = addr2name[a]
        # 同名地址可能有多个重载，取第一个
        return f"0x{a:08X} {names[0]}"

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    total = 0
    for name, vaddr, vsize, rawptr, rawsize in secs:
        if name not in (".text", "il2cpp"):
            continue
        code = d[rawptr:rawptr + min(vsize, rawsize)]
        print(f".text rva=0x{vaddr:X} size=0x{len(code):X}")
        # 逐字节找 E8 rel32：线性反汇编会被数据区带偏，这里用原始字节判断
        for i in range(len(code) - 4):
            if code[i] != 0xE8:
                continue
            rel = struct.unpack_from("<i", code, i + 1)[0]
            caller = vaddr + i
            tgt = (caller + 5 + rel) & 0xFFFFFFFFFFFF
            if tgt in targets:
                print(f"  call 0x{tgt:08X}  <- 0x{caller:08X}  {owner(caller)}")
                total += 1
    print("hits:", total)


if __name__ == "__main__":
    main(sys.argv[1:])
