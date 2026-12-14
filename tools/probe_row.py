"""读 TableRowUnitExp 表行（等级 -> 潜能点）与 TableGameConfig 配置上限。

用法: python tools/probe_row.py 43
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from engine import Game, load_class_cache        # noqa: E402


def main(argv):
    want_level = int(argv[0]) if argv else 43
    g = Game("ReverseCollapse.exe")
    cache = load_class_cache(g.process_key()) or {}
    snap = g.snapshot()
    tbl = snap.discover_all_classes(namespace="RCGame.Table")
    print(f"RCGame.Table 类型 {len(tbl)} 个")
    cls_row = tbl.get("TableRowUnitExp")
    print(f"TableRowUnitExp cls = 0x{cls_row or 0:X}")
    if not cls_row:
        return
    inst = snap.instances_of(cls_row)
    print(f"实例 {len(inst)} 个")
    rows = []
    for a in inst:
        lv = g.read_i32(a + 0x10)
        exp = g.read_i32(a + 0x14)
        tp = g.read_i32(a + 0x18)
        tpp = g.read_i32(a + 0x1C)
        if lv is None:
            continue
        rows.append((lv, exp, tp, tpp))
    rows.sort()
    print(f"解析到 {len(rows)} 行")
    for lv, exp, tp, tpp in rows:
        if abs(lv - want_level) <= 3:
            print(f"   level={lv:<5} exp={exp:<8} talentpoint={tp:<6} talentpoint_plus={tpp}")


if __name__ == "__main__":
    main(sys.argv[1:])
