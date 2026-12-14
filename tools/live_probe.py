"""联机探测（只读，不写游戏内存）：把可疑字段的真实值全部打出来。

做的事：
  1. 连进程，拿到 RCGame 类表（优先用 cache\classes.json）；
  2. **从 Il2CppClass 现场枚举字段名 -> 偏移**，验证我们写死的偏移对不对；
  3. 读 manager 链：curSaveData -> inheritData -> talentPoint；
  4. 读 ownedGP / costGP 原始值（判断有没有 MagicNum 异或）；
  5. 遍历背包/仓库/临时包/材料，逐个打印 itemId / num / maxcarry / type。

用法:
    python tools/live_probe.py                # 全量体检
    python tools/live_probe.py --fields       # 只验证字段偏移
    python tools/live_probe.py --items        # 只打道具
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import engine                                      # noqa: E402
from engine import (Game, load_class_cache, save_class_cache, MAGIC,  # noqa: E402
                    I_ITEMID, I_NUM, I_ROWDATA, TRI_MAXCARRY, TRI_TYPE,
                    PM_SAVEDATA, SD_INHERIT, INHERIT_TALENTPOINT,
                    PM_OWNED_GP, PM_COST_GP)

PM_STATIC = 0xB8
PM_LISTS = (("背包", 0x88), ("仓库", 0x90), ("配件", 0x98),
            ("临时包", 0xA0), ("材料", 0xA8), ("钥匙", 0xB0))

TYPE_ENUM = {0x02: "bool", 0x04: "sbyte", 0x05: "byte", 0x06: "short",
             0x07: "ushort", 0x08: "int", 0x09: "uint", 0x0A: "long",
             0x0B: "ulong", 0x0C: "float", 0x0D: "double", 0x0E: "string"}


def enum_fields(g, cls):
    """从 Il2CppClass 现场枚举 (name, offset, type_enum)。"""
    out = []
    fields_ptr = g.read_u64(cls + 0x80)
    if not fields_ptr:
        return out
    for i in range(80):
        fi = g.read_u64(fields_ptr + i * 8)
        if not fi:
            break
        name = g.read_cstr(g.read_u64(fi + 0x08), 64)
        if not name or not name.replace("_", "").replace("<", "").replace(">", "").isalnum():
            break
        tptr = g.read_u64(fi + 0x00)
        bits = g.read_u32(tptr + 8) if tptr else 0
        te = (bits >> 16) & 0xFF if bits else 0
        off = g.read_i32(fi + 0x18)
        out.append((name, off, te))
    return out


def main(argv):
    g = Game("ReverseCollapse.exe", verbose=True)
    key = g.process_key()
    classes = load_class_cache(key)
    if not classes:
        print("[probe] 无缓存，开始扫描内存（10~20s）…")
        snap = g.snapshot()
        classes = snap.discover_all_classes()
        save_class_cache(key, classes)
        del snap
    print(f"[probe] 类型 {len(classes)} 个, pid={g.pid}")

    if "--fields" in argv or not argv:
        print("\n=== 现场枚举字段偏移（验证写死值）===")
        for cname, want in (("ItemData", {0x10: "id", 0x14: "itemId", 0x18: "m_itemNum",
                                         0x20: "m_cachedDataRow"}),
                            ("TableRowItem", {0x30: "type", 0x4C: "maxcarry"}),
                            ("InheritData", {0x10: "talentPoint"}),
                            ("SaveData", {0x40: "inheritData"})):
            cls = classes.get(cname)
            if not cls:
                print(f"  !! 找不到类 {cname}")
                continue
            fs = enum_fields(g, cls)
            print(f"  --- {cname} ({len(fs)} fields) 类指针=0x{cls:X}")
            live = {o: n for n, o, _ in fs}
            for off, exp in want.items():
                got = live.get(off)
                flag = "OK " if got == exp else "!! "
                print(f"     {flag}+0x{off:02X} 期望 {exp:18s} 实际 {got}")
            if cname in ("ItemData", "InheritData"):
                for n, o, te in fs:
                    print(f"        +0x{o:02X}  {n:24s} {TYPE_ENUM.get(te, hex(te))}")

    mgr = None
    cls = classes.get("RCGamePlayManager")
    if cls:
        sf = g.read_u64(cls + PM_STATIC)
        mgr = g.read_u64(sf) if sf else None
    print(f"\n=== RCGamePlayManager 实例 = 0x{mgr or 0:X}")
    if not mgr:
        print("  （还没进游戏，manager 为空——需先读取存档进到整备/战斗界面）")
        return

    print("\n=== 潜能相关 ===")
    sd = g.read_u64(mgr + PM_SAVEDATA)
    inh = g.read_u64(sd + SD_INHERIT) if sd else 0
    tp = g.read_i32(inh + INHERIT_TALENTPOINT) if inh else None
    print(f"  curSaveData=0x{sd or 0:X}  inheritData=0x{inh or 0:X}  talentPoint={tp}")
    raw_gp = g.read_u32(mgr + PM_OWNED_GP)
    raw_cost = g.read_u32(mgr + PM_COST_GP)
    print(f"  ownedGP raw=0x{raw_gp:08X} ({raw_gp})  明文解={raw_gp ^ MAGIC}")
    print(f"  costGP  raw=0x{raw_cost:08X} ({raw_cost})  明文解={raw_cost ^ MAGIC}")

    if "--fields" in argv:
        return

    print("\n=== 道具列表 ===")
    for label, off in PM_LISTS:
        lst = g.read_u64(mgr + off)
        if not lst:
            print(f"  [{label}] 空指针")
            continue
        size = g.read_u32(lst + 0x18)
        items = g.read_u64(lst + 0x10)
        print(f"  [{label}] 0x{lst:X} size={size}")
        if not items or not size or size > 3000:
            continue
        for i in range(min(size, 40)):
            it = g.read_u64(items + 0x20 + i * 8)
            if not it:
                continue
            iid = g.read_i32(it + I_ITEMID)
            num = g.read_i32(it + I_NUM)
            row = g.read_u64(it + I_ROWDATA)
            mc = g.read_i32(row + TRI_MAXCARRY) if row else None
            ty = g.read_i32(row + TRI_TYPE) if row else None
            print(f"     [{i:2d}] item=0x{it:X} itemId={iid:<6} num={num:<5} "
                  f"row=0x{row or 0:X} maxcarry={mc} type={ty}")


if __name__ == "__main__":
    main(sys.argv[1:])
