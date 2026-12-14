"""离线自检：不启动游戏，用假内存验证 v1.6 新增逻辑。

覆盖：
  1. lock_items：按 maxCarry - margin 锁定，maxCarry 未知/不可堆叠的道具不动；
  2. read/write_talent_point：明文读写；
  3. read/write_owned_gp：明文与 MagicNum 异或两种模式都能写通；
  4. 潜能目标值解析：空串/非法值回落 99。

运行：python tools/selftest_v16.py
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from cheats import Trainer                      # noqa: E402
import engine                                   # noqa: E402
from engine import (I_ITEMID, I_NUM, I_ROWDATA, TRI_MAXCARRY, TRI_TYPE,
                    PM_SAVEDATA, SD_INHERIT, INHERIT_TALENTPOINT,
                    PM_OWNED_GP, MAGIC)         # noqa: E402


class FakeGame:
    """最小假内存：dict[addr] -> bytes，按 4/8 字节读写。"""

    def __init__(self):
        self.mem = {}
        self.writes = 0

    def _put(self, addr, data, size):
        self.mem[addr] = data.ljust(size, b"\0")[:size]

    def read(self, addr, size):
        out = bytearray()
        for i in range(size):
            out += self.mem.get(addr + i, b"\0")
        return bytes(out)

    def read_u8(self, a):
        return self.read(a, 1)[0]

    def read_i32(self, a):
        import struct
        return struct.unpack("<i", self.read(a, 4))[0]

    def read_u32(self, a):
        import struct
        return struct.unpack("<I", self.read(a, 4))[0]

    def read_u64(self, a):
        import struct
        return struct.unpack("<Q", self.read(a, 8))[0]

    def write(self, addr, data):
        for i, b in enumerate(data):
            self.mem[addr + i] = bytes([b])
        self.writes += 1
        return True

    def write_i32(self, a, v):
        import struct
        return self.write(a, struct.pack("<i", int(v)))

    def write_u32(self, a, v):
        import struct
        return self.write(a, struct.pack("<I", int(v) & 0xFFFFFFFF))


def put_i32(g, addr, v):
    import struct
    g.write(addr, struct.pack("<i", v))


def put_u64(g, addr, v):
    import struct
    g.write(addr, struct.pack("<Q", v))


def put_u32(g, addr, v):
    import struct
    g.write(addr, struct.pack("<I", int(v) & 0xFFFFFFFF))


def make_list(g, base, entries):
    """构造 IL2CPP List<T>：+0x10 items, +0x18 size；items 数组 +0x20 起放指针。"""
    arr = base + 0x400
    put_u64(g, base + 0x10, arr)
    put_i32(g, base + 0x18, len(entries))
    for i, p in enumerate(entries):
        put_u64(g, arr + 0x20 + i * 8, p)
    return base


def make_item(g, base, itemid, num, maxcarry, typ=0):
    put_i32(g, base + I_ITEMID, itemid)
    put_i32(g, base + I_NUM, num)
    row = base + 0x100
    put_u64(g, base + I_ROWDATA, row)
    put_i32(g, row + TRI_MAXCARRY, maxcarry)
    put_i32(g, row + TRI_TYPE, typ)
    return base


def check(name, cond, extra=""):
    print(f"  [{'PASS' if cond else 'FAIL'}] {name} {extra}")
    return bool(cond)


def main():
    ok = True
    g = FakeGame()
    tr = Trainer.__new__(Trainer)     # 跳过 __init__（不需要真进程）
    tr.g = g
    tr.c = {}
    tr.verbose = True
    tr.magic = None

    print("1) lock_items：maxCarry - margin")
    i1 = make_item(g, 0x100000, 1001, 5, 99)          # 可堆叠，上限 99
    i2 = make_item(g, 0x101000, 1002, 5, 0)           # 上限未知 → 不动
    i3 = make_item(g, 0x102000, 1003, 5, 99, typ=5)   # 不可堆叠 → 不动
    i4 = make_item(g, 0x103000, 1004, 0, 99)          # 数量 0 → 不动
    lst = make_list(g, 0x200000, [i1, i2, i3, i4])
    n, detail = tr.lock_items([(lst, "背包")], margin=20)
    ok &= check("改动格数 == 1", n == 1, f"(实际 {n}, 明细 {detail})")
    ok &= check("i1 锁到 99-20=79", g.read_i32(i1 + I_NUM) == 79, f"({g.read_i32(i1 + I_NUM)})")
    ok &= check("i2 上限未知不动", g.read_i32(i2 + I_NUM) == 5)
    ok &= check("i3 不可堆叠不动", g.read_i32(i3 + I_NUM) == 5)
    ok &= check("i4 数量0不动", g.read_i32(i4 + I_NUM) == 0)
    n2, _ = tr.lock_items([(lst, "背包")], margin=20)
    ok &= check("重复调用不重复写", n2 == 0, f"({n2})")

    print("2) talentPoint 明文读写")
    mgr = 0x300000
    sd = 0x310000
    inh = 0x320000
    put_u64(g, mgr + PM_SAVEDATA, sd)
    put_u64(g, sd + SD_INHERIT, inh)
    put_i32(g, inh + INHERIT_TALENTPOINT, 0)
    ok &= check("读初始 0", tr.read_talent_point(mgr) == 0)
    ok &= check("写入 50", tr.write_talent_point(50, mgr) is True)
    ok &= check("读回 50", tr.read_talent_point(mgr) == 50)

    print("3) ownedGP：明文 / 异或两种模式")
    put_i32(g, mgr + PM_OWNED_GP, 7)
    ok &= check("明文模式读 7", tr.read_owned_gp(mgr) == 7, f"({tr.read_owned_gp(mgr)})")
    ok &= check("明文模式写 80", tr.write_owned_gp(80, mgr) is True)
    ok &= check("读回 80", tr.read_owned_gp(mgr) == 80)

    # 模拟游戏开启混淆：把值改成 80^MAGIC，看读取是否还原
    put_u32(g, mgr + PM_OWNED_GP, 80 ^ MAGIC)
    gp = tr.read_owned_gp(mgr)
    ok &= check("混淆模式可解析回 80", gp == 80, f"(解析 {gp})")

    print("4) 潜能目标值解析")
    class V:
        def __init__(self, v): self.v = v
        def get(self): return self.v
    for raw, want in (("", 99), ("abc", 99), ("0", 1), ("50000", 9999), ("123", 123)):
        app = object.__new__(__import__("trainer_gui").TrainerApp)
        app.var_potential = V(raw)
        got = app._potential_target()
        ok &= check(f"输入 {raw!r} -> {want}", got == want, f"(得 {got})")

    print("\n结果:", "全部通过" if ok else "存在失败项")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
