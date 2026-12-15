"""离线自检 v1.10：用假内存验证道具/潜能/类型表完整性逻辑（不需要游戏）。

重点覆盖实测发现的坑：
  1. 潜能/道具要用 RCGamePlayManager（不是 RCMapBattleManager）；
  2. 道具只上调不下调，不可堆叠(type==5)/属性未知且从未见过正数的格子不动；
  3. 背包/临时包按 max(maxcarry, high_water) 锁定（超上限携带如"空袭导弹 15/mc=5"用 1 个立刻补回 15，1→0 自动恢复）；
  4. 仓库/材料按 max(99-margin, high_water) 补齐，小 maxcarry 与 row==0 均不跳过；
  5. 全局堆叠上限要能被抬高（消除 clamp 上限算成 0 的归零）；
  6. 残缺的类型表必须被拒绝（否则同一局游戏内一直显示"未进入战斗"）。

运行：D:\\python\\python.exe tools\\selftest_v17.py
"""
from __future__ import annotations

import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from cheats import Trainer, Unit                               # noqa: E402
from engine import (I_ITEMID, I_NUM, I_ROWDATA, TRI_MAXCARRY, TRI_TYPE,  # noqa: E402
                    TRI_CONSUME_TYPE, PM_ITEM_MAX, PM_SAVEDATA, SD_INHERIT,
                    INHERIT_TALENTPOINT, PM_DIC_CHAR, CH_COST_GENE, CH_UNITID,
                    U_DEF, U_MAXAP, U_AP, U_ATK, U_HIT, U_CRIT,
                    B_ROWDATA, B_WEAPON_ROW, B_HERO_WEAPON,
                    TB_MAXAP, TB_ATK, TB_HIT, TB_CRIT,
                    TW_ATK, TW_HIT, TW_CRIT, HW_ATK, HW_HIT, HW_CRIT,
                    classes_look_complete, MIN_CLASSES, REQUIRED_CLASSES)

MGR_STATIC_OFF = 0xB8      # Il2CppClass -> static_fields（与 cheats.MGR_STATIC_OFF 一致）


class FakeGame:
    def __init__(self):
        self.mem = {}

    def read(self, addr, size):
        return bytes(self.mem.get(addr + i, 0) for i in range(size))

    def read_u8(self, a):
        return self.read(a, 1)[0]

    def read_i32(self, a):
        return struct.unpack("<i", self.read(a, 4))[0]

    def read_u32(self, a):
        return struct.unpack("<I", self.read(a, 4))[0]

    def read_u64(self, a):
        return struct.unpack("<Q", self.read(a, 8))[0]

    def read_cstr(self, a, n=64):
        b = self.read(a, n)
        z = b.find(b"\0")
        return (b[:z] if z >= 0 else b).decode("utf-8", "replace")

    def write(self, addr, data):
        for i, b in enumerate(data):
            self.mem[addr + i] = b
        return True

    def write_i32(self, a, v):
        return self.write(a, struct.pack("<i", int(v)))

    def write_u32(self, a, v):
        return self.write(a, struct.pack("<I", int(v) & 0xFFFFFFFF))


def put_i32(g, a, v):
    g.write(a, struct.pack("<i", v))


def put_u64(g, a, v):
    g.write(a, struct.pack("<Q", v))


def make_item(g, base, itemid, num, maxcarry, typ=0):
    put_i32(g, base + I_ITEMID, itemid)
    put_i32(g, base + I_NUM, num)
    row = base + 0x100
    put_u64(g, base + I_ROWDATA, row)
    put_i32(g, row + TRI_MAXCARRY, maxcarry)
    put_i32(g, row + TRI_TYPE, typ)
    return base


def make_list(g, base, entries):
    arr = base + 0x400
    put_u64(g, base + 0x10, arr)
    put_i32(g, base + 0x18, len(entries))
    for i, p in enumerate(entries):
        put_u64(g, arr + 0x20 + i * 8, p)
    return base


def dict_of_objects(g, dic, pairs):
    """构造 Dictionary<int, object>：entry = hash(4) next(4) key(4) pad(4) value(8)"""
    entries = dic + 0x1000
    put_u64(g, dic + 0x18, entries)
    put_i32(g, dic + 0x20, len(pairs))
    for i, (k, v) in enumerate(pairs):
        b = entries + 0x20 + i * 24
        put_i32(g, b, 0)            # hashCode >= 0
        put_i32(g, b + 4, -1)
        put_i32(g, b + 8, k)
        put_u64(g, b + 16, v)
    return dic


def check(name, cond, extra=""):
    print(f"  [{'PASS' if cond else 'FAIL'}] {name} {extra}")
    return bool(cond)


def main():
    ok = True
    g = FakeGame()
    tr = Trainer.__new__(Trainer)
    tr.g, tr.c, tr.verbose, tr.magic = g, {}, True, None

    # ---- 假的 RCMapBattleManager 与 RCGamePlayManager
    battle_cls, play_cls = 0x100000, 0x200000
    battle_inst, play_inst = 0x300000, 0x400000
    put_u64(g, battle_cls + MGR_STATIC_OFF, 0x110000)
    put_u64(g, 0x110000, battle_inst)
    put_u64(g, play_cls + MGR_STATIC_OFF, 0x210000)
    put_u64(g, 0x210000, play_inst)
    tr.c = {"RCMapBattleManager": battle_cls, "RCGamePlayManager": play_cls}

    print("1) 管理器定位（潜能/道具必须走 RCGamePlayManager）")
    ok &= check("manager() 返回战斗管理器", tr.manager() == battle_inst)
    ok &= check("play_manager() 返回游戏管理器", tr.play_manager() == play_inst)

    print("2) 抬高全局堆叠上限")
    put_i32(g, play_inst + PM_ITEM_MAX, 99)
    ok &= check("抬高成功", tr.raise_item_maximum() is True)
    ok &= check(f"值变成 {tr.ITEM_MAX_RAISE}",
                g.read_i32(play_inst + PM_ITEM_MAX) == tr.ITEM_MAX_RAISE)
    ok &= check("已经更高时不重复写", tr.raise_item_maximum(100) is True)

    print("3) lock_items：背包补满携带上限 + 仓库/材料按 99-margin + 1->0 自恢复 + 缓存兜底")
    # 背包/临时包：含 mc=1,2,4,6,20,25,99 的各种道具
    b_mc1 = make_item(g, 0x500000, 1001, 1, 1, typ=1)      # mc=1 补到 1（且记住正数）
    b_mc6 = make_item(g, 0x500400, 1002, 4, 6, typ=7)      # mc=6 补到 6（旧版会跳过）
    b_mc20 = make_item(g, 0x500800, 1003, 18, 20, typ=7)   # mc=20 补到 20（旧版会跳过）
    b_mc25 = make_item(g, 0x500C00, 1004, 5, 25, typ=7)    # mc=25 补到 25（旧版会卡在 5）
    b_mc99 = make_item(g, 0x501000, 1005, 79, 99, typ=1)   # mc=99 补到 99
    b_acc = make_item(g, 0x501400, 60101, 1, 99, typ=5)    # type==5 → 跳过
    b_unk = make_item(g, 0x501800, 1006, 5, 0, typ=1)      # mc==0 上限未知 → 跳过
    b_zero = make_item(g, 0x501C00, 1007, 0, 6, typ=1)     # 从未见过正数且 fill_zero=False → 跳过
    bag_lst = make_list(g, 0x600000, [b_mc1, b_mc6, b_mc20, b_mc25, b_mc99, b_acc, b_unk, b_zero])

    # 仓库/材料：小 maxcarry 同样补到 99-margin，已有更高不下调
    d_small = make_item(g, 0x502000, 1002, 5, 6, typ=7)    # 仓库小 mc → 79
    d_zero = make_item(g, 0x502400, 1132, 0, 6, typ=1)     # 仓库归零 → fill_zero=True 补 79
    d_high = make_item(g, 0x502800, 1001, 125, 6, typ=7)   # 仓库已有 125 → 不下调
    m_mat = make_item(g, 0x502C00, 30001, 50, 99, typ=6)   # 材料 → 79
    depot_lst = make_list(g, 0x601000, [d_small, d_zero, d_high])
    mat_lst = make_list(g, 0x602000, [m_mat])

    n, detail = tr.lock_items(
        [(bag_lst, "背包"), (depot_lst, "仓库"), (mat_lst, "材料")],
        margin=20, fill_zero=False,
    )
    ok &= check("fill_zero=False 改了 6 格", n == 6, f"({n}, {detail})")
    ok &= check("背包 mc=6 -> 6", g.read_i32(b_mc6 + I_NUM) == 6)
    ok &= check("背包 mc=20 -> 20", g.read_i32(b_mc20 + I_NUM) == 20)
    ok &= check("背包 mc=25 -> 25", g.read_i32(b_mc25 + I_NUM) == 25)
    ok &= check("背包 mc=99 -> 99", g.read_i32(b_mc99 + I_NUM) == 99)
    ok &= check("背包 type==5 不动", g.read_i32(b_acc + I_NUM) == 1)
    ok &= check("背包上限未知不动", g.read_i32(b_unk + I_NUM) == 5)
    ok &= check("背包零值(未见过正数)不动", g.read_i32(b_zero + I_NUM) == 0)
    ok &= check("仓库小 mc -> 79", g.read_i32(d_small + I_NUM) == 79)
    ok &= check("仓库已有 125 不下调", g.read_i32(d_high + I_NUM) == 125)
    ok &= check("材料 -> 79", g.read_i32(m_mat + I_NUM) == 79)

    # 模拟战斗中 mc=1 道具用掉归零 + 新格子 row==0 兜底
    put_i32(g, b_mc1 + I_NUM, 0)
    b_norow = 0x503000
    put_i32(g, b_norow + I_ITEMID, 1002)
    put_i32(g, b_norow + I_NUM, 1)
    put_u64(g, b_norow + I_ROWDATA, 0)
    bag_lst2 = make_list(g, 0x603000, [b_mc1, b_norow])
    n_rec, det_rec = tr.lock_items([(bag_lst2, "背包")], margin=20, fill_zero=False)
    ok &= check("1->0 自动恢复 & row==0 命中缓存兜底", n_rec == 2, f"({n_rec}, {det_rec})")
    ok &= check("b_mc1 恢复为 1", g.read_i32(b_mc1 + I_NUM) == 1)
    ok &= check("b_norow 按缓存 mc=6 补到 6", g.read_i32(b_norow + I_NUM) == 6)

    # fill_zero=True 补回仓库归零格子，margin=0 时仓库/材料补到 99
    n2, _ = tr.lock_items([(bag_lst, "背包"), (depot_lst, "仓库"), (mat_lst, "材料")],
                          margin=0, fill_zero=True)
    ok &= check("fill_zero=True + margin=0 补回归零并拉到 99",
                g.read_i32(b_zero + I_NUM) == 6 and
                g.read_i32(d_zero + I_NUM) == 99 and
                g.read_i32(d_small + I_NUM) == 99 and
                g.read_i32(m_mat + I_NUM) == 99,
                f"(n2={n2})")

    print("3b) 高水位锁定（空袭导弹 15/mc=5 + row==0 大堆叠 + reset_item_tracking + 防串号）")
    b_missile = make_item(g, 0x504000, 1021, 15, 5, typ=7)  # 实机空袭导弹：num=15, mc=5
    m_norow = 0x504400
    put_i32(g, m_norow + I_ITEMID, 30009)
    put_i32(g, m_norow + I_NUM, 107)
    put_u64(g, m_norow + I_ROWDATA, 0)                      # 实机材料 30009：row=0, num=107
    bag_hw = make_list(g, 0x604000, [b_missile])
    mat_hw = make_list(g, 0x604800, [m_norow])

    # 首轮学习高水位（不改数）
    n_hw0, _ = tr.lock_items([(bag_hw, "背包"), (mat_hw, "材料")], margin=20, fill_zero=False)
    ok &= check("首轮学习高水位不下调 (n=0)", n_hw0 == 0 and g.read_i32(b_missile + I_NUM) == 15)

    # 模拟战斗使用 1 发空袭导弹 (15->14) + 材料消耗 1 个 (107->106)
    put_i32(g, b_missile + I_NUM, 14)
    put_i32(g, m_norow + I_NUM, 106)
    n_hw1, det_hw1 = tr.lock_items([(bag_hw, "背包"), (mat_hw, "材料")], margin=20, fill_zero=False)
    ok &= check("15->14 / 107->106 均立刻补回",
                n_hw1 == 2 and g.read_i32(b_missile + I_NUM) == 15 and g.read_i32(m_norow + I_NUM) == 107,
                f"({n_hw1}, {det_hw1})")

    # 模拟拾取增加到 17，再消耗 1 个变成 16 -> 应补回 17
    put_i32(g, b_missile + I_NUM, 17)
    tr.lock_items([(bag_hw, "背包")], margin=20, fill_zero=False)
    put_i32(g, b_missile + I_NUM, 16)
    tr.lock_items([(bag_hw, "背包")], margin=20, fill_zero=False)
    ok &= check("拾取到 17 后消耗 16 -> 补回 17", g.read_i32(b_missile + I_NUM) == 17)

    # 同地址换 itemId 不串号：换为 itemId=1032 (mc=4, num=4) 不受之前 17 影响
    put_i32(g, b_missile + I_ITEMID, 1032)
    put_i32(g, b_missile + 0x100 + TRI_MAXCARRY, 4)
    put_i32(g, b_missile + I_NUM, 4)
    tr.lock_items([(bag_hw, "背包")], margin=20, fill_zero=False)
    ok &= check("同地址换 itemId 不串用旧高水位", g.read_i32(b_missile + I_NUM) == 4)

    # reset_item_tracking 后不再保留旧高水位
    put_i32(g, b_missile + I_ITEMID, 1021)
    put_i32(g, b_missile + I_NUM, 15)
    tr.lock_items([(bag_hw, "背包")], margin=20, fill_zero=False)
    tr.reset_item_tracking()
    put_i32(g, b_missile + I_NUM, 8)
    tr.lock_items([(bag_hw, "背包")], margin=20, fill_zero=False)
    ok &= check("reset_item_tracking 后按新值 8 重新学习", g.read_i32(b_missile + I_NUM) == 8)

    print("4) 潜能：talentPoint 链 + costGenePoint 清零")
    sd, inh = 0x700000, 0x710000
    put_u64(g, play_inst + PM_SAVEDATA, sd)
    put_u64(g, sd + SD_INHERIT, inh)
    put_i32(g, inh + INHERIT_TALENTPOINT, 0)
    ok &= check("读到 talentPoint", tr.read_talent_point() == 0)
    ok &= check("写 talentPoint", tr.write_talent_point(50) is True)
    ok &= check("读回 50", tr.read_talent_point() == 50)

    c1, c2 = 0x800000, 0x801000
    put_i32(g, c1 + CH_UNITID, 10000); put_i32(g, c1 + CH_COST_GENE, 440)
    put_i32(g, c2 + CH_UNITID, 10100); put_i32(g, c2 + CH_COST_GENE, 345)
    dic_obj = 0x810000
    put_u64(g, play_inst + PM_DIC_CHAR, dic_obj)      # 字段里存的是"字典对象指针"
    dict_of_objects(g, dic_obj, [(10000, c1), (10100, c2)])
    chars = tr.characters()
    ok &= check("读出 2 个角色", len(chars) == 2, f"({[(u, c) for _, u, c in chars]})")
    n3, det3 = tr.reset_gene_cost()
    ok &= check("清零 2 个角色", n3 == 2, f"({det3})")
    ok &= check("costGenePoint 已归零", g.read_i32(c1 + CH_COST_GENE) == 0)
    prev = tr.gene_point_preview(row_talent=425)
    # 上面刚把 talentPoint 写成 50，所以面板 = Min(上限, 50+425) - 0 = 475
    ok &= check("面板预览 = 50+425 = 475", all(v == 475 for _, _, v in prev), f"({prev})")

    print("5) 类型表完整性（残缺缓存必须被拒绝）")
    full = {f"C{i}": 0 for i in range(MIN_CLASSES + 10)}
    ok &= check("空表被拒", classes_look_complete({})[0] is False)
    ok &= check("12 个类型被拒（本次事故的真身）",
                classes_look_complete({f"C{i}": 0 for i in range(12)})[0] is False)
    ok &= check("够多但缺关键类被拒", classes_look_complete(full)[0] is False)
    ok &= check("完整表通过",
                classes_look_complete({**full, **{k: 0 for k in REQUIRED_CLASSES}})[0] is True)

    print("6) 免伤还原（含重启修改器/读档带入残留 99999 的情况）")
    # 场景 A：进场已带 99999/99999（表原值 0/60），remember={}（模拟重开修改器或读档）
    u_res = Unit()
    u_res.ub, u_res.ud, u_res.group = 0x900000, 0x901000, Trainer.PLAYER_GROUP
    put_u64(g, u_res.ub + 0x168, 0x902000)
    put_i32(g, 0x902000 + tr.TB_DEF, 0)
    put_i32(g, 0x902000 + tr.TB_ARMOR, 60)
    put_i32(g, u_res.ud + U_DEF, tr.IMMUNE_DEF)
    put_i32(g, u_res.ud + tr.U_ARMOR, tr.IMMUNE_DEF)
    rem = {}
    w_res, _ = tr.apply_immune_stats([u_res], rem, on=True)
    ok &= check("自带 99999 时 remember 不误记 99999（查表记 0/60）",
                w_res == 0 and rem.get(u_res.ud) == (0, 60), f"(rem={rem})")
    rst_res = tr.restore_stats_from_table(units=[u_res], remember={})
    ok &= check("即使未在本局写过也能还原残留 99999 -> 0/60",
                rst_res == 1 and g.read_i32(u_res.ud + U_DEF) == 0
                and g.read_i32(u_res.ud + tr.U_ARMOR) == 60, f"(rst={rst_res})")

    # 场景 B：正常单位 Def=10, Armor=42（表里写 0/0），开启免伤再关闭优先按 remember 还原
    u_norm = Unit()
    u_norm.ub, u_norm.ud, u_norm.group = 0x910000, 0x911000, Trainer.PLAYER_GROUP
    put_u64(g, u_norm.ub + 0x168, 0x912000)
    put_i32(g, 0x912000 + tr.TB_DEF, 0)
    put_i32(g, 0x912000 + tr.TB_ARMOR, 0)
    put_i32(g, u_norm.ud + U_DEF, 10)
    put_i32(g, u_norm.ud + tr.U_ARMOR, 42)
    rem2 = {}
    w1, _ = tr.apply_immune_stats([u_norm], rem2, on=True)
    w2, _ = tr.apply_immune_stats([u_norm], rem2, on=True)
    ok &= check("正常单位开启免伤写一次，第二轮不重复写",
                w1 == 2 and w2 == 0
                and g.read_i32(u_norm.ud + U_DEF) == tr.IMMUNE_DEF
                and g.read_i32(u_norm.ud + tr.U_ARMOR) == tr.IMMUNE_DEF)
    rst1 = tr.restore_stats_from_table(units=[u_norm], remember=rem2)
    rst2 = tr.restore_stats_from_table(units=[u_norm], remember=rem2)
    ok &= check("关闭免伤优先按 remember 精确还原 10/42 且二次调用为 0",
                rst1 == 1 and rst2 == 0 and rem2 == {}
                and g.read_i32(u_norm.ud + U_DEF) == 10
                and g.read_i32(u_norm.ud + tr.U_ARMOR) == 42)

    print("7) 战斗零消耗（consume_type = 2，含经典模式 1 格上限 & 重启残留还原）")
    nc_mine = make_item(g, 0x950000, 900006, 1, 1, typ=1)    # 经典模式 1 格上限 破片绊雷 (ct=0)
    nc_acc = make_item(g, 0x950400, 60101, 1, 99, typ=5)     # 配件 (ct=0) → 跳过
    nc_nat = make_item(g, 0x950800, 999999, 1, 1, typ=1)     # 游戏原生无限道具 ct=1 → 不动
    put_i32(g, nc_nat + 0x100 + TRI_CONSUME_TYPE, 1)
    nc_lst = make_list(g, 0x960000, [nc_mine, nc_acc, nc_nat])
    w_nc1 = tr.apply_no_consume([(nc_lst, "背包")])
    w_nc2 = tr.apply_no_consume([(nc_lst, "背包")])
    ok &= check("仅修改 ct=0 的非配件道具为 2，二轮不重复写",
                w_nc1 == 1 and w_nc2 == 0
                and g.read_i32(nc_mine + 0x100 + TRI_CONSUME_TYPE) == tr.NO_CONSUME_MARK
                and g.read_i32(nc_acc + 0x100 + TRI_CONSUME_TYPE) == 0
                and g.read_i32(nc_nat + 0x100 + TRI_CONSUME_TYPE) == 1,
                f"(w1={w_nc1}, w2={w_nc2})")
    r_nc1 = tr.restore_no_consume([(nc_lst, "背包")])
    ok &= check("restore_no_consume 将 2 还原为 0，保持原生 1 不变",
                r_nc1 == 1
                and g.read_i32(nc_mine + 0x100 + TRI_CONSUME_TYPE) == 0
                and g.read_i32(nc_nat + 0x100 + TRI_CONSUME_TYPE) == 1)
    # 模拟重启修改器：_consume_remember 为空但表行残留 2
    put_i32(g, nc_mine + 0x100 + TRI_CONSUME_TYPE, tr.NO_CONSUME_MARK)
    tr._consume_cache().clear()
    r_nc2 = tr.restore_no_consume([(nc_lst, "背包")])
    ok &= check("重启后 remember 为空仍能清理残留 2 -> 0",
                r_nc2 == 1 and g.read_i32(nc_mine + 0x100 + TRI_CONSUME_TYPE) == 0
                and g.read_i32(nc_nat + 0x100 + TRI_CONSUME_TYPE) == 1)

    print("8) 最大行动力 / 攻击强化 / 命中率 / 暴击率（含英雄/普通单位/敌方隔离/残留还原）")
    hero_cls, ub_cls = 0x220000, 0x230000
    tr.c["UnitHero"] = hero_cls
    tr.c["UnitBattle"] = ub_cls

    def make_combat_unit(base, grp, is_hero, maxap, atk, hit, crit, watk, whit, wcrit):
        u = Unit()
        u.ub, u.ud, u.group = base, base + 0x100, grp
        u.maxap, u.ap = maxap, maxap
        put_u64(g, u.ub, hero_cls if is_hero else ub_cls)
        tb = base + 0x200
        put_u64(g, u.ub + B_ROWDATA, tb)
        put_i32(g, tb + TB_MAXAP, maxap)
        put_i32(g, tb + TB_ATK, atk)
        put_i32(g, tb + TB_HIT, hit)
        put_i32(g, tb + TB_CRIT, crit)
        put_i32(g, u.ud + U_MAXAP, maxap)
        put_i32(g, u.ud + U_AP, maxap)
        put_i32(g, u.ud + U_ATK, atk)
        put_i32(g, u.ud + U_HIT, hit)
        put_i32(g, u.ud + U_CRIT, crit)
        if watk or whit or wcrit:
            wp = base + 0x300
            if is_hero:
                put_u64(g, u.ub + B_HERO_WEAPON, wp)
                put_i32(g, wp + HW_ATK, watk)
                put_i32(g, wp + HW_HIT, whit)
                put_i32(g, wp + HW_CRIT, wcrit)
            else:
                put_u64(g, u.ub + B_WEAPON_ROW, wp)
                put_i32(g, wp + TW_ATK, watk)
                put_i32(g, wp + TW_HIT, whit)
                put_i32(g, wp + TW_CRIT, wcrit)
        return u

    u_hero = make_combat_unit(0xA00000, Trainer.PLAYER_GROUP, True, 10, 0, 25, 0, 60, 70, 10)
    u_npc = make_combat_unit(0xA10000, Trainer.PLAYER_GROUP, False, 10, 0, 48, 0, 18, 20, 5)
    u_zero = make_combat_unit(0xA20000, Trainer.PLAYER_GROUP, False, 10, 0, 0, 0, 0, 0, 0)
    u_enemy = make_combat_unit(0xA30000, 1, False, 8, 5, 60, 10, 20, 50, 10)
    all_u = [u_hero, u_npc, u_zero, u_enemy]

    # 最大行动力：10 -> 30 -> 20，再还原
    rem_ap = {}
    ok &= check("MaxAp 10 -> 30 仅改 3 个我方单位",
                tr.apply_maxap(all_u, rem_ap, 30) == 3
                and g.read_i32(u_hero.ud + U_MAXAP) == 30
                and g.read_i32(u_hero.ud + U_AP) == 30
                and g.read_i32(u_enemy.ud + U_MAXAP) == 8)
    ok &= check("MaxAp 30 -> 20 时同步夹回 AP=20",
                tr.apply_maxap(all_u, rem_ap, 20) == 3
                and g.read_i32(u_hero.ud + U_MAXAP) == 20
                and g.read_i32(u_hero.ud + U_AP) == 20)
    ok &= check("restore_maxap 还原为 10 且夹回 AP=10",
                tr.restore_maxap(units=all_u, remember=rem_ap) == 3
                and g.read_i32(u_hero.ud + U_MAXAP) == 10
                and g.read_i32(u_hero.ud + U_AP) == 10)
    put_i32(g, u_npc.ud + U_MAXAP, 30); put_i32(g, u_npc.ud + U_AP, 30)
    ok &= check("无记忆时按表行 TB_MAXAP 还原残留 MaxAp",
                tr.restore_maxap(units=all_u, remember={}) == 1
                and g.read_i32(u_npc.ud + U_MAXAP) == 10
                and g.read_i32(u_npc.ud + U_AP) == 10)

    # 攻击强化：5 倍 -> 固定 500 -> 还原
    rem_atk = {}
    ok &= check("攻击 5 倍：英雄 60*5=300、NPC 18*5=90、0攻跳过、敌方不动",
                tr.apply_attack(all_u, rem_atk, mode="mult", value=5.0) == 2
                and tr.unit_total_atk(u_hero) == 300
                and tr.unit_total_atk(u_npc) == 90
                and g.read_i32(u_zero.ud + U_ATK) == 0
                and g.read_i32(u_enemy.ud + U_ATK) == 5)
    ok &= check("固定攻击 500：英雄 ud=440(总500)、NPC ud=482(总500)",
                tr.apply_attack(all_u, rem_atk, mode="fixed", value=500) == 3
                and g.read_i32(u_hero.ud + U_ATK) == 440
                and g.read_i32(u_npc.ud + U_ATK) == 482
                and tr.unit_total_atk(u_zero) == 500
                and g.read_i32(u_enemy.ud + U_ATK) == 5)
    ok &= check("restore_attack 还原全部为 0，敌人仍为 5",
                tr.restore_attack(units=all_u, remember=rem_atk) == 3
                and g.read_i32(u_hero.ud + U_ATK) == 0
                and g.read_i32(u_npc.ud + U_ATK) == 0
                and g.read_i32(u_zero.ud + U_ATK) == 0
                and g.read_i32(u_enemy.ud + U_ATK) == 5)

    # 命中率 & 暴击率
    rem_hit, rem_crit = {}, {}
    ok &= check("命中率 999%：英雄 ud=929(总999)、NPC ud=979(总999)、敌方不动",
                tr.apply_hit(all_u, rem_hit, 999) == 3
                and g.read_i32(u_hero.ud + U_HIT) == 929
                and tr.unit_total_hit(u_hero) == 999
                and g.read_i32(u_npc.ud + U_HIT) == 979
                and tr.unit_total_hit(u_npc) == 999
                and g.read_i32(u_enemy.ud + U_HIT) == 60)
    ok &= check("restore_hit 还原为 25/48/0",
                tr.restore_hit(units=all_u, remember=rem_hit) == 3
                and g.read_i32(u_hero.ud + U_HIT) == 25
                and g.read_i32(u_npc.ud + U_HIT) == 48
                and g.read_i32(u_zero.ud + U_HIT) == 0)

    ok &= check("暴击率 100%：英雄 ud=90(总100)、NPC ud=95(总100)、敌方不动",
                tr.apply_crit(all_u, rem_crit, 100) == 3
                and g.read_i32(u_hero.ud + U_CRIT) == 90
                and tr.unit_total_crit(u_hero) == 100
                and g.read_i32(u_npc.ud + U_CRIT) == 95
                and tr.unit_total_crit(u_npc) == 100
                and g.read_i32(u_enemy.ud + U_CRIT) == 10)
    ok &= check("restore_crit 还原为 0/0/0",
                tr.restore_crit(units=all_u, remember=rem_crit) == 3
                and g.read_i32(u_hero.ud + U_CRIT) == 0
                and g.read_i32(u_npc.ud + U_CRIT) == 0
                and g.read_i32(u_zero.ud + U_CRIT) == 0)

    print("\n结果:", "全部通过" if ok else "存在失败项")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
