"""联机应用 + 验证 v1.7（会写游戏内存，但只写"增益"方向）。

用法:
    python tools/apply_v17.py --check     # 只看风险，不写
    python tools/apply_v17.py --apply     # 抬高上限 + 补齐道具 + 清零已花费潜能
"""
from __future__ import annotations

import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from engine import (Game, load_class_cache, I_ITEMID, I_NUM, I_ROWDATA,  # noqa: E402
                    TRI_MAXCARRY, TRI_TYPE)
from cheats import Trainer                                              # noqa: E402

PM_STATIC = 0xB8
PM_LISTS = (("背包", 0x88), ("仓库", 0x90), ("配件", 0x98),
            ("临时包", 0xA0), ("材料", 0xA8), ("钥匙", 0xB0))
PM_ITEM_MAX = 0x298


def collect(g, mgr):
    per = defaultdict(list)
    for label, off in PM_LISTS:
        lst = g.read_u64(mgr + off)
        if not lst:
            continue
        size = g.read_u32(lst + 0x18)
        items = g.read_u64(lst + 0x10)
        if not items or not size or size > 3000:
            continue
        for i in range(size):
            it = g.read_u64(items + 0x20 + i * 8)
            if not it:
                continue
            iid = g.read_i32(it + I_ITEMID)
            num = g.read_i32(it + I_NUM)
            row = g.read_u64(it + I_ROWDATA)
            mc = g.read_i32(row + TRI_MAXCARRY) if row else None
            ty = g.read_i32(row + TRI_TYPE) if row else None
            if iid and iid > 0:
                per[iid].append((label, num, mc, ty))
    return per


def risk_report(g, mgr, tag):
    cap = g.read_i32(mgr + PM_ITEM_MAX) or 99
    per = collect(g, mgr)
    zero_risk = 0
    for iid, rows in per.items():
        total = sum(r[1] for r in rows if isinstance(r[1], int))
        for label, num, mc, ty in rows:
            if not isinstance(num, int):
                continue
            maxv = max(0, num + min(cap - total, cap))
            if maxv == 0 and num > 0:
                zero_risk += 1
    print(f"[{tag}] itemMaximum={cap}  会被写成 0 的格子数 = {zero_risk}")
    return zero_risk


def main(argv):
    g = Game("ReverseCollapse.exe")
    classes = load_class_cache(g.process_key())
    mgr = g.read_u64(g.read_u64(classes["RCGamePlayManager"] + PM_STATIC))
    tr = Trainer(g, classes, verbose=False)
    print(f"manager=0x{mgr:X}")

    risk_report(g, mgr, "修复前")

    if "--apply" not in argv:
        print("(只检查，未写入。加 --apply 才会写)")
        return

    ok = tr.raise_item_maximum()
    print(f"抬高全局上限 -> {ok}，现在 itemMaximum={g.read_i32(mgr + PM_ITEM_MAX)}")

    lists = [(g.read_u64(mgr + off), label) for label, off in PM_LISTS[:5]]
    n, detail = tr.lock_items(lists, margin=20, fill_zero=True)
    print(f"补齐道具格子 {n} 个（示例 {detail[:5]}）")

    gn, gdetail = tr.reset_gene_cost()
    print(f"已花费潜能清零角色 {gn} 个：{gdetail}")

    risk_report(g, mgr, "修复后")
    print("\n潜能预览（unitId, 已花费, 面板值）:")
    for row in tr.gene_point_preview(row_talent=425) or []:
        print("   ", row)


if __name__ == "__main__":
    main(sys.argv[1:])
