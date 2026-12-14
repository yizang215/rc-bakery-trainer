"""探测战斗管理器状态：为什么修改器显示"未进入战斗"。

只读。用法: python tools/probe_battle.py
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from engine import (Game, load_class_cache, U_TABLEID, U_ISNPC, U_GROUP,  # noqa: E402
                    U_LEVEL, U_MAXHP, U_HP, U_AP, U_MAXAP, B_UNITDATA, B_ISDEAD)

MGR_STATIC = 0xB8
MGR_TURN = 0x1D4
MGR_ROUND = 0x1D8
MGR_GROUPS = 0x600
MGR_LISTUNITS = 0x5F0
MGR_CURUNIT = 0x1A8


def read_list(g, lst, maxn=500):
    if not lst:
        return None
    size = g.read_u32(lst + 0x18)
    items = g.read_u64(lst + 0x10)
    if size is None or items is None:
        return None
    out = []
    for i in range(min(size, maxn)):
        out.append(g.read_u64(items + 0x20 + i * 8))
    return out


def main(argv):
    g = Game("ReverseCollapse.exe")
    classes = None if "--rescan" in argv else load_class_cache(g.process_key())
    if classes and len(classes) < 100:
        print(f"!! 缓存只有 {len(classes)} 个类型，判定为不完整 → 强制重扫")
        classes = None
    if not classes:
        print("开始全量扫描内存（10~20s）…")
        snap = g.snapshot()
        classes = snap.discover_all_classes()
        del snap
        print(f"扫描得到 {len(classes)} 个类型")
    print(f"类型 {len(classes)} 个")
    bcls = classes.get("RCMapBattleManager")
    print(f"RCMapBattleManager class = 0x{(bcls or 0):X}")
    if not bcls:
        print("!! 仍然找不到 RCMapBattleManager，列出含 Battle 的类名：")
        for k in sorted(classes):
            if "Battle" in k or "Map" in k:
                print("   ", k)
        return
    sf = g.read_u64(bcls + MGR_STATIC)
    mgr = g.read_u64(sf) if sf else 0
    print(f"★ 战斗管理器实例 = 0x{mgr:X}   {'(空 → 修改器判定"未进入战斗")' if not mgr else ''}")
    if not mgr:
        return
    print(f"  curBattleTurn(+0x1D4) = {g.read_i32(mgr + MGR_TURN)}")
    print(f"  curBattleRound(+0x1D8)= {g.read_i32(mgr + MGR_ROUND)}")
    print(f"  curUnit(+0x1A8)       = 0x{(g.read_u64(mgr + MGR_CURUNIT) or 0):X}")

    print("\n--- aryGroupBattleUnits(+0x600) ---")
    agb = g.read_u64(mgr + MGR_GROUPS)
    print(f"  数组指针 = 0x{agb or 0:X}")
    if agb:
        n = g.read_u32(agb + 0x18)
        print(f"  数组长度 = {n}")
        for gi in range(min(n or 0, 16)):
            lst = g.read_u64(agb + 0x20 + gi * 8)
            arr = read_list(g, lst)
            print(f"    group[{gi}] list=0x{(lst or 0):X} size={len(arr) if arr is not None else None}")

    print("\n--- m_listUnits(+0x5F0) 全单位 ---")
    arr = read_list(g, g.read_u64(mgr + MGR_LISTUNITS))
    print(f"  数量 = {len(arr) if arr is not None else None}")
    if arr:
        for i, ub in enumerate(arr[:40]):
            if not ub:
                continue
            ud = g.read_u64(ub + B_UNITDATA)
            if not ud:
                continue
            print(f"   [{i:2d}] ub=0x{ub:X} ud=0x{ud:X} table={g.read_i32(ud+U_TABLEID):<8}"
                  f" npc={g.read_u8(ud+U_ISNPC)} group={g.read_i32(ud+U_GROUP):<4}"
                  f" lv={g.read_i32(ud+U_LEVEL):<4}"
                  f" hp={g.read_i32(ud+U_HP)}/{g.read_i32(ud+U_MAXHP)}"
                  f" dead={g.read_u8(ub+B_ISDEAD)}")


if __name__ == "__main__":
    main(sys.argv[1:])
