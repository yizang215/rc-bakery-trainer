"""潜能（基因点）链路实测：把面板公式的每个输入都读出来。

面板值 = Max(0, Min(配置上限, talentPoint + 该等级表潜能点) - CharacterData.costGenePoint)
（依据 GetGenePoint 0xB59C30 / GetTotalGenePoint 0xB59AB0 反汇编）

用法: python tools/probe_gene.py
"""
from __future__ import annotations

import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from engine import Game, load_class_cache, MAGIC      # noqa: E402

PM_STATIC = 0xB8
PM_SAVEDATA = 0x28
SD_INHERIT = 0x40
INHERIT_TP = 0x10
SD_NEWGAMEPLUS = 0x50
SD_CURMAPGAMEDATA = 0x28
GD_PLAYERLEVEL = 0x68
PM_PLAYERLEVEL = 0x280
PM_DICCHAR = 0x60
PM_OWNEDGP = 0x2A8
PM_COSTGP = 0x2A4
CH_COSTGENE = 0x50
CH_UNITID = 0x10


def dict_entries(g, dic, vsize=8):
    """读 Dictionary<int, T>；返回 [(key, value), ...]"""
    if not dic:
        return []
    entries = g.read_u64(dic + 0x18)
    count = g.read_i32(dic + 0x20)
    if not entries or not count or count > 5000:
        return []
    stride = 8 + 4 + vsize          # hash(4)+next(4)+key(4)+pad+v
    stride = (stride + 7) // 8 * 8
    out = []
    for i in range(count):
        base = entries + 0x20 + i * stride
        h = g.read_i32(base)
        if h is None or h < 0:
            continue
        k = g.read_i32(base + 8)
        v = g.read_u64(base + 16) if vsize == 8 else g.read_i32(base + 12)
        out.append((k, v))
    return out


def main():
    g = Game("ReverseCollapse.exe")
    classes = load_class_cache(g.process_key())
    mgr = g.read_u64(g.read_u64(classes["RCGamePlayManager"] + PM_STATIC))
    print(f"manager = 0x{mgr:X}")
    if not mgr:
        print("还没读取存档")
        return

    sd = g.read_u64(mgr + PM_SAVEDATA)
    inh = g.read_u64(sd + SD_INHERIT) if sd else 0
    ngp = g.read_i32(sd + SD_NEWGAMEPLUS) if sd else None
    gd = g.read_u64(sd + SD_CURMAPGAMEDATA) if sd else 0
    lvl_gd = g.read_i32(gd + GD_PLAYERLEVEL) if gd else None
    lvl_mgr = g.read_i32(mgr + PM_PLAYERLEVEL)

    print(f"saveData=0x{sd or 0:X}  inheritData=0x{inh or 0:X}  newGamePlus={ngp}")
    print(f"playerLevel: manager+0x280={lvl_mgr}  GameData+0x68={lvl_gd}")
    tp = g.read_i32(inh + INHERIT_TP) if inh else None
    print(f"★ talentPoint = {tp}   (inheritData 空则此项无意义)")
    raw_gp = g.read_u32(mgr + PM_OWNEDGP)
    raw_cost = g.read_u32(mgr + PM_COSTGP)
    print(f"ownedGP raw={raw_gp} (明文解 {raw_gp ^ MAGIC})   "
          f"costGP raw={raw_cost} (明文解 {raw_cost ^ MAGIC})")

    print("\n=== 角色 costGenePoint（面板要减掉的部分）===")
    dic = g.read_u64(mgr + PM_DICCHAR)
    rows = dict_entries(g, dic, vsize=8)
    print(f"角色数 {len(rows)}")
    for k, v in rows[:20]:
        if not v:
            continue
        uid = g.read_i32(v + CH_UNITID)
        cost = g.read_i32(v + CH_COSTGENE)
        print(f"   unitId={uid:<8} costGenePoint={cost}")


if __name__ == "__main__":
    main()
