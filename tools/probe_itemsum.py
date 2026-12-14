"""按 itemId 汇总所有背包列表的数量，检验游戏约束：总量必须 <= itemMaximum(99)。

依据（反汇编）：
  PileItemToList(0xB69930) 内对每个同 itemId 堆叠调用 set_itemNum(0xFD6E60)
  set_itemNum: max = Mathf.Max(0, cur + GetItemMaxAdd(itemId))
               GetItemMaxAdd = min(itemMaximum - Σ(所有堆叠), itemMaximum)
  若 Σ(所有堆叠) > itemMaximum + cur，则 max 会算成 0 → 该格被写成 0。

用法: python tools/probe_itemsum.py
"""
from __future__ import annotations

import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from engine import Game, load_class_cache, I_ITEMID, I_NUM, I_ROWDATA, TRI_MAXCARRY  # noqa: E402

PM_STATIC = 0xB8
PM_LISTS = (("背包", 0x88), ("仓库", 0x90), ("配件", 0x98),
            ("临时包", 0xA0), ("材料", 0xA8))
PM_ITEMMAX = 0x298


def main():
    g = Game("ReverseCollapse.exe")
    classes = load_class_cache(g.process_key())
    mgr = g.read_u64(g.read_u64(classes["RCGamePlayManager"] + PM_STATIC))
    print(f"manager=0x{mgr:X}  itemMaximum={g.read_i32(mgr + PM_ITEMMAX)}")
    cap = g.read_i32(mgr + PM_ITEMMAX) or 99

    per_item = defaultdict(list)      # itemId -> [(list, num, maxcarry)]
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
            if iid and iid > 0:
                per_item[iid].append((label, num, mc))

    bad = []
    for iid, rows in sorted(per_item.items()):
        total = sum(r[1] for r in rows if isinstance(r[1], int))
        if total > cap or len(rows) > 1:
            bad.append((iid, total, rows))
    print(f"\n=== 单 itemId 总览（>1 堆叠 或 总量 > {cap}）===")
    for iid, total, rows in bad:
        flag = "★超限" if total > cap else "     "
        print(f"  {flag} itemId={iid:<7} 总={total:<5} 堆叠数={len(rows)}  {rows}")

    print("\n=== 会被写成 0 的风险判定 ===")
    risk = 0
    for iid, rows in per_item.items():
        total = sum(r[1] for r in rows if isinstance(r[1], int))
        for label, num, mc in rows:
            if not isinstance(num, int):
                continue
            # set_itemNum 的 clamp 上限
            maxv = max(0, num + min(cap - total, cap))
            if maxv == 0 and num > 0:
                print(f"  ★ itemId={iid} [{label}] num={num} 总={total} → clamp 上限=0，会被写成 0")
                risk += 1
    print(f"风险格子数 {risk}")


if __name__ == "__main__":
    main()
