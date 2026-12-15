"""修改器核心：定位战斗管理器 / 我方单位 / 道具，并实现各类修改。

数据结构（全部来自 Il2CppDumper 的 dump，Unity 2019.4 IL2CPP）：
  RCGame.RCMapBattleManager
    static s_Instance            <- Il2CppClass.static_fields(+0xB8) + 0
    +0x1D4  int  curBattleTurn          1=玩家回合 2=其它 3=其它
    +0x1D8  int  curBattleRound
    +0x3C8  bool playerGroupUnhurt      ★ 游戏自带的"我方整组不受伤害"开关
    +0x600  List<UnitBattle>[] aryGroupBattleUnits  下标=group
  RCGame.UnitBattle
    +0x40  UnitData unitData
    +0x68  bool isDead
  RCGame.UnitData
    +0x10  int TableId          +0x14 bool IsNpc      +0x20 int Group
    +0x24  int Level            +0x28 MaxHp +0x2C MaxAp +0x30 MaxSp
    +0x80  int m_hp  +0x84 m_ap  +0x88 m_sp  +0x8C m_ep  +0x90 m_forceField
    （m_hp/m_ap/m_sp/m_ep/m_forceField 可能被 RCGameDefine.MagicNum 用 0x13414D1 异或，
      本模块自动判断：若写入值读回不一致就先异或再写。）
  RCGame.ItemData
    +0x10 int id  +0x14 int itemId  +0x18 int m_itemNum
"""
from __future__ import annotations

import struct
import threading
import time

from engine import (Game, Snapshot, MAGIC, CLS_NAME_OFF,
                    U_TABLEID, U_ISNPC, U_GROUP, U_LEVEL, U_MAXHP, U_MAXAP, U_MAXSP,
                    U_HP, U_AP, U_SP, U_EP, U_FORCEFIELD, U_ATK, U_DEF, U_HIT, U_CRIT,
                    I_ID, I_ITEMID, I_NUM, I_ROWDATA, TRI_MAXCARRY, TRI_TYPE,
                    TRI_CONSUME_TYPE,
                    PM_SAVEDATA, SD_INHERIT, INHERIT_TALENTPOINT,
                    PM_OWNED_GP, PM_COST_GP, PM_ITEM_MAX, PM_DIC_CHAR,
                    CH_COST_GENE, CH_UNITID,
                    B_UNITDATA, B_ISDEAD, B_ROWDATA, B_WEAPON_ROW, B_HERO_WEAPON,
                    TB_MAXAP, TB_ATK, TB_HIT, TB_CRIT, TB_ARMOR, TB_DEF,
                    TW_ATK, TW_HIT, TW_CRIT, HW_ATK, HW_HIT, HW_CRIT)

MGR_STATIC_OFF = 0xB8        # Il2CppClass -> static_fields
MGR_TURN = 0x1D4
MGR_ROUND = 0x1D8
MGR_UNHURT = 0x3C8
MGR_GROUPS = 0x600
MGR_LISTUNITS = 0x5F0
MGR_CURUNIT = 0x1A8


class Unit:
    __slots__ = ("ub", "ud", "table", "group", "level", "maxhp", "maxap", "maxsp",
                 "hp", "ap", "sp", "ep", "ff", "dead", "isnpc")

    def __repr__(self):
        return (f"<Unit tbl={self.table} grp={self.group} npc={self.isnpc} "
                f"hp={self.hp}/{self.maxhp} ap={self.ap}/{self.maxap} "
                f"sp={self.sp}/{self.maxsp} ep={self.ep}")


class Trainer:
    def __init__(self, game: Game, classes: dict, verbose=True):
        self.g = game
        self.c = classes
        self.verbose = verbose
        need = ("RCMapBattleManager", "UnitBattle", "UnitData", "ItemData")
        self.ok = all(k in classes for k in need[:3])
        self.magic = None          # None=未知, True/False=已判定
        self._item_meta_cache: dict[int, tuple[int, int]] = {}
        self._item_high_water: dict[tuple[int, int], int] = {}
        self._consume_remember: dict[int, int] = {}

    # ------------------------------------------------------------ 管理器
    def manager(self):
        cls = self.c.get("RCMapBattleManager")
        if not cls:
            return None
        sf = self.g.read_u64(cls + MGR_STATIC_OFF)
        if not sf:
            return None
        return self.g.read_u64(sf) or None

    # 注意：潜能 / 道具都挂在 **RCGamePlayManager** 上，不是 RCMapBattleManager。
    # v1.6 曾把潜能写到战斗管理器上（读出来永远是 None），所以看起来"没反应"。
    def play_manager(self):
        cls = self.c.get("RCGamePlayManager")
        if not cls:
            return None
        sf = self.g.read_u64(cls + MGR_STATIC_OFF)
        if not sf:
            return None
        return self.g.read_u64(sf) or None

    def battle_round(self, mgr=None):
        mgr = mgr or self.manager()
        return self.g.read_i32(mgr + MGR_ROUND) if mgr else None

    def cur_control_group(self, mgr=None):
        """与游戏 get_curControlGroup 一致：turn 2 -> 1, turn 3 -> 2, 其它 -> 0。"""
        mgr = mgr or self.manager()
        if not mgr:
            return 0
        turn = self.g.read_i32(mgr + MGR_TURN)
        if turn == 2:
            return 1
        if turn == 3:
            return 2
        return 0

    # ------------------------------------------------------------ 单位枚举
    def _group_lists(self, mgr):
        """返回 {group_index: [UnitBattle,...]}"""
        out = {}
        agb = self.g.read_u64(mgr + MGR_GROUPS)
        if not agb:
            return out
        n = self.g.read_u32(agb + 0x18) or 0
        for gi in range(min(n, 16)):
            lst = self.g.read_u64(agb + 0x20 + gi * 8)
            if not lst:
                continue
            size = self.g.read_u32(lst + 0x18) or 0
            items = self.g.read_u64(lst + 0x10)
            if not items or size <= 0 or size > 500:
                out[gi] = []
                continue
            arr = []
            for i in range(size):
                ub = self.g.read_u64(items + 0x20 + i * 8)
                if ub:
                    arr.append(ub)
            out[gi] = arr
        return out

    def read_unit(self, ub):
        ud = self.g.read_u64(ub + B_UNITDATA)
        if not ud:
            return None
        u = Unit()
        u.ub, u.ud = ub, ud
        u.table = self.g.read_u32(ud + U_TABLEID)
        u.isnpc = self.g.read_u8(ud + U_ISNPC)
        u.group = self.g.read_i32(ud + U_GROUP)
        u.level = self.g.read_i32(ud + U_LEVEL)
        u.maxhp = self.g.read_u32(ud + U_MAXHP)
        u.maxap = self.g.read_u32(ud + U_MAXAP)
        u.maxsp = self.g.read_u32(ud + U_MAXSP)
        u.hp = self.g.read_u32(ud + U_HP)
        u.ap = self.g.read_u32(ud + U_AP)
        u.sp = self.g.read_u32(ud + U_SP)
        u.ep = self.g.read_u32(ud + U_EP)
        u.ff = self.g.read_u32(ud + U_FORCEFIELD)
        u.dead = self.g.read_u8(ub + B_ISDEAD)
        return u

    def units(self):
        """返回 (mgr, control_group, {group: [Unit,...]})"""
        mgr = self.manager()
        if not mgr:
            return None, 0, {}
        ccg = self.cur_control_group(mgr)
        gl = self._group_lists(mgr)
        res = {}
        for gi, ubs in gl.items():
            arr = []
            for ub in ubs:
                u = self.read_unit(ub)
                if u:
                    arr.append(u)
            res[gi] = arr
        return mgr, ccg, res

    PLAYER_GROUP = 0        # 玩家阵营（游戏里 get_curControlGroup 在玩家回合恒返回 0）

    def player_units(self):
        """我方单位 = aryGroupBattleUnits[PLAYER_GROUP]（阵营分组）。

        血泪教训（2026-10-26）：**不能**用 UnitData.IsNpc == 0 判定我方 ——
        敌方某些单位（例如 table=6100401 的载具）该字段同样是 0，
        结果把免伤写到了敌人身上，玩家打它只剩 1 点伤害。
        游戏自己的 get_isPlayerControllable 也是比较 curControlGroup 与单位 Group，
        所以按阵营分组才是正确口径。
        """
        mgr, ccg, groups = self.units()
        return groups.get(self.PLAYER_GROUP, [])

    def enemy_units(self):
        mgr, ccg, groups = self.units()
        out = []
        for gi, arr in groups.items():
            if gi != ccg:
                out.extend(arr)
        return out

    # ------------------------------------------------------------ 我方免伤（只动我方）
    # 注意（2026-10-26 血泪教训）：**不要**去写 SkillAttrType 里的"受伤减免"类属性
    # （2 HurtDef_D / 70 HurtNormalDef_d / 73 AttackDef_B / 74 AttackNormalDef_b / 12 Parry）。
    # 实测把 73/74 写成 100000 后，该单位**打别人只有 1 点伤害**（它们是攻击方系数），
    # 而不是保护自己。因此这里只保留 read_attr_cache() 用于诊断，不再写任何技能属性。
    def read_attr_cache(self, ub):
        """读 UnitBattle.skillData(+0x48) -> SkillData.dicCacheSkillAttr(+0x30)，仅供诊断。"""
        g = self.g
        sk = g.read_u64(ub + 0x48)
        if not sk:
            return {}
        dic = g.read_u64(sk + 0x30)
        if not dic:
            return {}
        entries = g.read_u64(dic + 0x18)
        count = g.read_i32(dic + 0x20)
        if not entries or not count or count > 1024:
            return {}
        out = {}
        for i in range(count):
            raw = g.read(entries + 0x20 + i * 16, 16)
            if not raw:
                break
            h = int.from_bytes(raw[0:4], "little", signed=True)
            if h < 0:
                continue
            k = int.from_bytes(raw[8:12], "little", signed=True)
            out[k] = (entries + 0x20 + i * 16 + 12,
                      int.from_bytes(raw[12:16], "little", signed=True))
        return out

    # ---- 技能无冷却（只清我方 CooldownData.count，不增删列表）----
    # RCGame.CooldownData: +0x10 cooldown_group  +0x14 skillId  +0x18 count（剩余冷却）
    # RCGame.SkillData:   +0x10 List<CooldownData> listCooldown
    SK_LIST_COOLDOWN = 0x10
    SK_SKILLDATA = 0x48      # UnitBattle.skillData
    CD_COUNT = 0x18

    def read_cooldowns(self, ub):
        """读某单位的冷却列表 -> [(cd_addr, skillId, count), ...]（诊断/清零都用它）。"""
        g = self.g
        sk = g.read_u64(ub + self.SK_SKILLDATA)
        if not sk:
            return []
        lst = g.read_u64(sk + self.SK_LIST_COOLDOWN)
        if not lst:
            return []
        size = g.read_u32(lst + 0x18)
        items = g.read_u64(lst + 0x10)
        if not items or not size or size > 256:
            return []
        out = []
        for i in range(size):
            cd = g.read_u64(items + 0x20 + i * 8)
            if not cd:
                continue
            out.append((cd, g.read_i32(cd + 0x14), g.read_i32(cd + self.CD_COUNT)))
        return out

    def clear_cooldowns(self, units):
        """把我方单位所有技能的剩余冷却清零。返回 (清零条数, 命中单位数)。"""
        g = self.g
        n = nu = 0
        for u in units:
            if u.group != self.PLAYER_GROUP:
                continue
            hit = False
            for cd, skill_id, count in self.read_cooldowns(u.ub):
                if count and count > 0:
                    if g.write_i32(cd + self.CD_COUNT, 0):
                        n += 1
                        hit = True
            if hit:
                nu += 1
        return n, nu

    # ---- 免伤：把我方单位的防御 / 护甲拉满（数据字段，只写我方）----
    U_ARMOR = 0x58           # UnitData.Armor
    IMMUNE_DEF = 99999
    TB_DEF = 0x88            # TableRowUnitBattle.def   -> UnitData.Def
    TB_ARMOR = 0x7C          # TableRowUnitBattle.armor -> UnitData.Armor

    def _unit_table_def_armor(self, ub):
        """读取单位表行 TableRowUnitBattle(ub+0x168) 的基础 Def/Armor。"""
        row = self.g.read_u64(ub + 0x168) if ub else 0
        if not row:
            return None, None
        td = self.g.read_i32(row + self.TB_DEF)
        ta = self.g.read_i32(row + self.TB_ARMOR)
        if td is not None and abs(td) >= 100000:
            td = None
        if ta is not None and abs(ta) >= 100000:
            ta = None
        return td, ta

    def restore_stats_from_table(self, units=None, remember: dict | None = None):
        """把单位里值为 IMMUNE_DEF 的 防御/护甲，优先按 remember 其次按游戏表数据还原。

        units=None 时遍历全阵营单位；传入 units 时仅检查这些单位（适合 F1 关闭时轻量守护）。
        返回修复的单位数。
        """
        g = self.g
        fixed = 0
        if units is None:
            _mgr, _ccg, groups = self.units()
            targets = [u for arr in groups.values() for u in arr]
        else:
            targets = list(units)
        for u in targets:
            if not u:
                continue
            d = g.read_i32(u.ud + U_DEF)
            a = g.read_i32(u.ud + self.U_ARMOR)
            if d != self.IMMUNE_DEF and a != self.IMMUNE_DEF:
                if remember is not None:
                    remember.pop(u.ud, None)
                continue
            d0, a0 = remember.pop(u.ud, (None, None)) if remember is not None else (None, None)
            td, ta = self._unit_table_def_armor(u.ub)
            if d == self.IMMUNE_DEF:
                val_d = d0 if (d0 is not None and d0 != self.IMMUNE_DEF and abs(d0) < 100000) else (td if td is not None else 0)
                g.write_i32(u.ud + U_DEF, val_d)
            if a == self.IMMUNE_DEF:
                val_a = a0 if (a0 is not None and a0 != self.IMMUNE_DEF and abs(a0) < 100000) else (ta if ta is not None else 0)
                g.write_i32(u.ud + self.U_ARMOR, val_a)
            fixed += 1
        return fixed

    def apply_immune_stats(self, units, remember: dict, on=True):
        """on=True 时把友方 Def/Armor 写成极大值；on=False 时按 remember/表还原。

        remember: {ud_addr: (def_orig, armor_orig)}
        返回 (写入数, 还原数)
        """
        g = self.g
        wrote = restored = 0
        for u in units:
            if on and u.group != self.PLAYER_GROUP:   # 双保险：只写我方阵营
                continue
            if on:
                d = g.read_i32(u.ud + U_DEF)
                a = g.read_i32(u.ud + self.U_ARMOR)
                if u.ud not in remember:
                    td, ta = self._unit_table_def_armor(u.ub)
                    orig_d = td if (d is None or d == self.IMMUNE_DEF) else d
                    orig_a = ta if (a is None or a == self.IMMUNE_DEF) else a
                    remember[u.ud] = (orig_d, orig_a)
                if d is not None and d != self.IMMUNE_DEF:
                    if g.write_i32(u.ud + U_DEF, self.IMMUNE_DEF):
                        wrote += 1
                if a is not None and a != self.IMMUNE_DEF:
                    if g.write_i32(u.ud + self.U_ARMOR, self.IMMUNE_DEF):
                        wrote += 1
            else:
                if u.ud in remember:
                    d0, a0 = remember.pop(u.ud)
                    if d0 is not None and d0 != self.IMMUNE_DEF:
                        g.write_i32(u.ud + U_DEF, d0)
                    if a0 is not None and a0 != self.IMMUNE_DEF:
                        g.write_i32(u.ud + self.U_ARMOR, a0)
                    restored += 1
        return wrote, restored

    # ---- 战斗属性扩展（v1.13：最大行动力 / 攻击力与倍数 / 命中率 / 暴击率）----
    def _unit_table_field(self, ub, off: int) -> int | None:
        """读取 TableRowUnitBattle(ub+B_ROWDATA) 指定偏移的 int 字段，越界返回 None。"""
        row = self.g.read_u64(ub + B_ROWDATA) if ub else 0
        if not row:
            return None
        val = self.g.read_i32(row + off)
        return val if (val is not None and abs(val) < 100000) else None

    def _unit_weapon_stat(self, ub, hero_off: int, table_off: int) -> int:
        """读取单位武器加成：UnitHero 走 +0x1D0 缓存，普通 UnitBattle 走 +0x178 表行。"""
        if not ub:
            return 0
        g = self.g
        hero_cls = self.c.get("UnitHero")
        if hero_cls and g.read_u64(ub) == hero_cls:
            hw = g.read_u64(ub + B_HERO_WEAPON)
            val = g.read_i32(hw + hero_off) if hw else None
        else:
            wr = g.read_u64(ub + B_WEAPON_ROW)
            val = g.read_i32(wr + table_off) if wr else None
        return val if (val is not None and abs(val) < 100000) else 0

    def unit_weapon_atk(self, ub) -> int:
        return self._unit_weapon_stat(ub, HW_ATK, TW_ATK)

    def unit_weapon_hit(self, ub) -> int:
        return self._unit_weapon_stat(ub, HW_HIT, TW_HIT)

    def unit_weapon_crit(self, ub) -> int:
        return self._unit_weapon_stat(ub, HW_CRIT, TW_CRIT)

    def unit_total_atk(self, u: Unit) -> int:
        return (self.g.read_i32(u.ud + U_ATK) or 0) + self.unit_weapon_atk(u.ub)

    def unit_total_hit(self, u: Unit) -> int:
        return (self.g.read_i32(u.ud + U_HIT) or 0) + self.unit_weapon_hit(u.ub)

    def unit_total_crit(self, u: Unit) -> int:
        return (self.g.read_i32(u.ud + U_CRIT) or 0) + self.unit_weapon_crit(u.ub)

    def _restore_unit_field(self, units, remember: dict | None, ud_off: int, tb_off: int,
                            on_restored=None) -> int:
        """把单位的某个 UnitData 字段按 remember 或游戏表数据还原。"""
        g = self.g
        if units is None:
            _mgr, _ccg, groups = self.units()
            targets = [u for arr in groups.values() for u in arr]
        else:
            targets = list(units)
        fixed = 0
        for u in targets:
            if not u:
                continue
            cur = g.read_i32(u.ud + ud_off)
            if cur is None:
                continue
            if remember is not None and u.ud in remember:
                orig = remember.pop(u.ud)
            else:
                orig = self._unit_table_field(u.ub, tb_off)
            if orig is None or cur == orig:
                continue
            if g.write_i32(u.ud + ud_off, orig):
                fixed += 1
                if on_restored is not None:
                    on_restored(u, orig)
        return fixed

    def apply_maxap(self, units, remember: dict, target_maxap: int) -> int:
        """设置我方单位 UnitData.MaxAp，并同步调整当前 AP 以立即生效。"""
        g = self.g
        target = max(1, min(999, int(target_maxap)))
        wrote = 0
        for u in units:
            if not u or u.group != self.PLAYER_GROUP:
                continue
            cur = g.read_i32(u.ud + U_MAXAP)
            if cur is None:
                continue
            if u.ud not in remember:
                remember[u.ud] = cur
            if cur != target:
                if g.write_i32(u.ud + U_MAXAP, target):
                    wrote += 1
                    u.maxap = target
                    cur_ap = g.read_i32(u.ud + U_AP)
                    if cur_ap is not None and ((target > cur and cur_ap < target) or cur_ap > target):
                        if self.write_field(u.ud, U_AP, target, target):
                            u.ap = target
        return wrote

    def restore_maxap(self, units=None, remember: dict | None = None) -> int:
        """还原我方单位 MaxAp（调回后若当前 AP 超出上限则夹回）。"""
        def _clamp_ap(u: Unit, orig: int):
            u.maxap = orig
            cur_ap = self.g.read_i32(u.ud + U_AP)
            if cur_ap is not None and cur_ap > orig:
                if self.write_field(u.ud, U_AP, orig, orig):
                    u.ap = orig
        return self._restore_unit_field(units, remember, U_MAXAP, TB_MAXAP, on_restored=_clamp_ap)

    def apply_attack(self, units, remember: dict, mode: str = "mult", value: float = 5.0) -> int:
        """修改我方单位 UnitData.Atk：mode='mult' 为攻击倍数，'fixed' 为固定总攻击。"""
        g = self.g
        wrote = 0
        for u in units:
            if not u or u.group != self.PLAYER_GROUP:
                continue
            cur = g.read_i32(u.ud + U_ATK)
            if cur is None:
                continue
            if u.ud not in remember:
                remember[u.ud] = cur
            orig_atk = remember[u.ud]
            watk = self.unit_weapon_atk(u.ub)
            if mode == "mult":
                mult = max(0.1, min(1000.0, float(value)))
                base_total = max(0, orig_atk + watk)
                if base_total == 0:
                    continue
                want = max(0, orig_atk + int(round(base_total * (mult - 1.0))))
            else:
                fixed = max(1, min(999999, int(round(float(value)))))
                want = max(0, fixed - watk)
            if cur != want and g.write_i32(u.ud + U_ATK, want):
                wrote += 1
        return wrote

    def restore_attack(self, units=None, remember: dict | None = None) -> int:
        return self._restore_unit_field(units, remember, U_ATK, TB_ATK)

    def _apply_combat_pct(self, units, remember: dict, ud_off: int, weapon_fn, target: int,
                          min_v: int, max_v: int) -> int:
        """把 Hit / Critical 补到指定总百分比（扣除武器自带部分写入 UnitData）。"""
        g = self.g
        tgt = max(min_v, min(max_v, int(target)))
        wrote = 0
        for u in units:
            if not u or u.group != self.PLAYER_GROUP:
                continue
            cur = g.read_i32(u.ud + ud_off)
            if cur is None:
                continue
            if u.ud not in remember:
                remember[u.ud] = cur
            want = max(0, tgt - weapon_fn(u.ub))
            if cur != want and g.write_i32(u.ud + ud_off, want):
                wrote += 1
        return wrote

    def apply_hit(self, units, remember: dict, target_hit: int = 999) -> int:
        return self._apply_combat_pct(units, remember, U_HIT, self.unit_weapon_hit, target_hit, 1, 9999)

    def restore_hit(self, units=None, remember: dict | None = None) -> int:
        return self._restore_unit_field(units, remember, U_HIT, TB_HIT)

    def apply_crit(self, units, remember: dict, target_crit: int = 100) -> int:
        return self._apply_combat_pct(units, remember, U_CRIT, self.unit_weapon_crit, target_crit, 1, 999)

    def restore_crit(self, units=None, remember: dict | None = None) -> int:
        return self._restore_unit_field(units, remember, U_CRIT, TB_CRIT)

    # ------------------------------------------------------------ 写入
    def _probe_magic(self, u: Unit):
        """判断 m_hp 是否被 MagicNum 异或。判定依据：读回值是否等于期望值由调用方处理。"""
        return self.magic if self.magic is not None else False

    def write_field(self, ud, off, value, expect_max):
        """写一个可能被混淆的 int 字段；写入后读回校验，自动切换 plain/obfuscated。"""
        cur = self.g.read_u32(ud + off)
        if cur is not None and cur == value:
            return True
        # 先按"明文"写
        self.g.write_i32(ud + off, value)
        if self.g.read_u32(ud + off) == (value & 0xFFFFFFFF):
            return True
        # 再按"异或混淆"写
        self.g.write_u32(ud + off, (value ^ MAGIC) & 0xFFFFFFFF)
        return self.g.read_u32(ud + off) == ((value ^ MAGIC) & 0xFFFFFFFF)

    def fill_unit(self, u: Unit, hp=True, ap=True, sp=True, ep=True, ep_value=99,
                  maxhp_mult=1):
        ok = []
        if hp and u.maxhp:
            target = u.maxhp * maxhp_mult
            if maxhp_mult > 1 and target != u.maxhp:
                self.write_field(u.ud, U_MAXHP, target, target)
            # 若当前 hp 明显超出上限（旧存档坏值），直接覆盖为上限
            self.write_field(u.ud, U_HP, target, target)
            ok.append("hp")
        if ap and u.maxap:
            self.write_field(u.ud, U_AP, u.maxap, u.maxap)
            ok.append("ap")
        if sp and u.maxsp:
            self.write_field(u.ud, U_SP, u.maxsp, u.maxsp)
            ok.append("sp")
        if ep:
            self.write_field(u.ud, U_EP, ep_value, ep_value)
            ok.append("ep")
        return ok

    def set_player_unhurt(self, on=True, mgr=None):
        mgr = mgr or self.manager()
        if not mgr:
            return False
        return self.g.write(mgr + MGR_UNHURT, b"\x01" if on else b"\x00")

    # ------------------------------------------------------------ 道具
    def item_instances(self, snap: Snapshot):
        cls = self.c.get("ItemData")
        if not cls:
            return []
        out = []
        for a in snap.instances_of(cls):
            iid = self.g.read_i32(a + I_ID)
            item = self.g.read_i32(a + I_ITEMID)
            num = self.g.read_i32(a + I_NUM)
            if None in (iid, item, num):
                continue
            if 0 <= iid < 1_000_000 and 0 < item < 100_000 and 0 <= num < 100_000:
                out.append((a, iid, item, num))
        return out

    def fill_items(self, snap, count=99, only_positive=True):
        n = 0
        for a, iid, item, num in self.item_instances(snap):
            if only_positive and num <= 0:
                continue
            if num < count:
                if self.g.write_i32(a + I_NUM, count):
                    n += 1
        return n

    # ---- 道具锁数量（v1.10：高水位锁定 + 背包/临时包保携带上限 + 仓库/材料按余量补齐）
    # 真正根因（2026-10-30 反汇编 + 2026-12-15 实机复核，见 docs\技术说明.md 第 15/17/18 节）：
    #   1. PileItemToList(0xB69930) 会调用 set_itemNum(0xFD6E60)，当 itemMaximum=99 且
    #      跨背包总量 > 99 时 clamp 上限为 0 → 格子被写成 0。对策：抬高 manager+0x298 到 9999。
    #   2. TableRowItem.maxcarry(+0x4C) 是基础单格携带上限（消耗品多为 2~20），但关卡预设、
    #      背包升级/科技或战前自带堆叠经常超过 maxcarry（如实机关卡 105010 中"空袭导弹"
    #      itemId=1021 当前 15 个但 maxcarry=5；破片手雷 70 个但 maxcarry=6）。
    #      v1.9 按 target=maxcarry 锁定导致 15→14 不会被补回，直到掉到 5 以下。
    #   3. 未懒加载的表行 m_cachedDataRow 可能为 0（如实机材料 30009 num=107, row=0）。
    # 对策（v1.10）：
    #   ① 抬高 itemMaximum 到 9999（防归零）；
    #   ② 记录开启 F4 期间每格 (item_addr, itemId) 的历史最高正数 high_water；
    #   ③ 背包 / 临时包：target = max(maxcarry, high_water)，无论预设高于上限还是低于上限，
    #      消耗 1 个立刻补回；1→0 用尽也自动补回；
    #   ④ 仓库 / 材料：target = max(1, max(99, maxcarry) - margin, high_water)，且 row==0 不跳过；
    #   ⑤ 仅跳过明确不可堆叠的配件（type == 5），只上调不下调。
    ITEM_MARGIN = 20
    ITEM_MAX_RAISE = 9999
    STORAGE_BASE_CAP = 99
    STORAGE_LABELS = ("仓库", "材料")

    def _meta_cache(self) -> dict[int, tuple[int, int]]:
        cache = getattr(self, "_item_meta_cache", None)
        if cache is None:
            cache = {}
            self._item_meta_cache = cache
        return cache

    def _high_water(self) -> dict[tuple[int, int], int]:
        hw = getattr(self, "_item_high_water", None)
        if hw is None:
            hw = {}
            self._item_high_water = hw
        return hw

    def reset_item_tracking(self):
        """清空已记录的道具高水位（关闭 F4 或重连时调用）。"""
        self._high_water().clear()

    def item_meta(self, it, iid=None) -> tuple[int, int | None]:
        """读 ItemData 对应表行的 (maxcarry, type)，支持按 itemId 缓存兜底。"""
        row = self.g.read_u64(it + I_ROWDATA)
        if row:
            mc = self.g.read_i32(row + TRI_MAXCARRY)
            t = self.g.read_i32(row + TRI_TYPE)
            mc_val = mc if (mc is not None and 0 < mc <= 100000) else 0
            if iid is not None and iid > 0 and t is not None:
                self._meta_cache()[iid] = (mc_val, t)
            return mc_val, t
        if iid is not None and iid in self._meta_cache():
            return self._meta_cache()[iid]
        return 0, None

    def item_maxcarry(self, it) -> int:
        """读该 ItemData 对应表行的堆叠上限；读不到给 0（表示未知）。"""
        iid = self.g.read_i32(it + I_ITEMID)
        mc, _ = self.item_meta(it, iid)
        return mc

    def item_is_stackable(self, it) -> bool:
        """TableRowItem.type == 5 表示该格不参与并入（PileItemToList 会跳过它）。"""
        iid = self.g.read_i32(it + I_ITEMID)
        _, t = self.item_meta(it, iid)
        return t is not None and t != 5

    def raise_item_maximum(self, value=None, mgr=None) -> bool:
        """抬高全局堆叠上限缓存（playManager+0x298），这是消除"归零"的关键一步。"""
        mgr = mgr or self.play_manager()
        if not mgr:
            return False
        want = self.ITEM_MAX_RAISE if value is None else int(value)
        cur = self.g.read_i32(mgr + PM_ITEM_MAX)
        if cur is None:
            return False
        if cur >= want:
            return True
        self.g.write_i32(mgr + PM_ITEM_MAX, want)
        return (self.g.read_i32(mgr + PM_ITEM_MAX) or 0) >= want

    def lock_items(self, lists, margin=None, fill_zero=False):
        """按高水位与容器类型补齐道具数量。

        背包/临时包：target = max(maxcarry, high_water)，既补满携带上限又守住超上限堆叠；
        仓库/材料：target = max(1, max(99, maxcarry) - margin, high_water)；
        仅跳过明确不可堆叠的配件（type == 5），未懒加载表行（row == 0）照常保护；
        只上调、不下调；fill_zero=True 或曾见过正数的格子归零后自动补回。
        返回 (改动格数, 明细[(label,itemId,old,new)])。
        """
        g = self.g
        margin = self.ITEM_MARGIN if margin is None else max(0, int(margin))
        hw = self._high_water()
        changed = 0
        detail = []
        for lst, label in lists:
            if not lst:
                continue
            size = g.read_u32(lst + 0x18)
            items = g.read_u64(lst + 0x10)
            if not items or not size or size > 3000:
                continue
            is_storage = label in self.STORAGE_LABELS
            for i in range(size):
                it = g.read_u64(items + 0x20 + i * 8)
                if not it:
                    continue
                iid = g.read_i32(it + I_ITEMID)
                num = g.read_i32(it + I_NUM)
                if iid is None or num is None or iid <= 0:
                    continue
                mc, typ = self.item_meta(it, iid)
                if typ == 5:
                    continue
                key = (it, iid)
                if 0 < num < 100_000 and num > hw.get(key, 0):
                    hw[key] = num
                hi = hw.get(key, 0)
                if num <= 0 and not fill_zero and hi <= 0:
                    continue
                if is_storage:
                    base = max(self.STORAGE_BASE_CAP, mc if mc > 0 else 0)
                    target = max(1, base - margin, hi)
                else:
                    target = max(mc if mc > 0 else 0, hi)
                    if target <= 0:
                        continue
                if num < target:                 # 只上调，绝不减少玩家已有道具
                    if g.write_i32(it + I_NUM, target):
                        changed += 1
                        detail.append((label, iid, num, target))
        return changed, detail

    # ---- 战斗零消耗（v1.12：改 TableRowItem.consume_type = 2）----------------
    # 反汇编证据（EndUseItem 0xB527B0）：
    #   cmp dword ptr [row+0xE4], 0; jne 跳过扣减 —— 非 0 即不扣数量、不 RemoveItem 删格。
    #   全库仅 4 处 UI 文本格式化精确判断 == 1（隐藏数字），写 2 既零消耗又保留真实数字显示。
    NO_CONSUME_MARK = 2

    def _consume_cache(self) -> dict[int, int]:
        rem = getattr(self, "_consume_remember", None)
        if rem is None:
            rem = {}
            self._consume_remember = rem
        return rem

    def _iter_list_items(self, lists):
        """遍历 [(lst, label), ...] 中所有有效 ItemData*。"""
        g = self.g
        for lst, _label in lists or ():
            if not lst:
                continue
            size = g.read_u32(lst + 0x18)
            items = g.read_u64(lst + 0x10)
            if not items or not size or size > 3000:
                continue
            for i in range(size):
                it = g.read_u64(items + 0x20 + i * 8)
                if it:
                    yield it

    def apply_no_consume(self, lists) -> int:
        """把可堆叠道具的表行 consume_type(0xE4) 设为 2，使 EndUseItem 跳过扣减/删格。"""
        g = self.g
        rem = self._consume_cache()
        wrote = 0
        seen_rows = set()
        for it in self._iter_list_items(lists):
            row = g.read_u64(it + I_ROWDATA)
            if not row or row in seen_rows:
                continue
            seen_rows.add(row)
            typ = g.read_i32(row + TRI_TYPE)
            if typ == 5:
                continue
            ct = g.read_i32(row + TRI_CONSUME_TYPE)
            if ct == 0:
                rem.setdefault(row, 0)
                if g.write_i32(row + TRI_CONSUME_TYPE, self.NO_CONSUME_MARK):
                    wrote += 1
            elif ct == self.NO_CONSUME_MARK:
                rem.setdefault(row, 0)
        return wrote

    def restore_no_consume(self, lists=None) -> int:
        """把被写成 NO_CONSUME_MARK(2) 的 consume_type 还原为 0（含重启后残留）。"""
        g = self.g
        rem = self._consume_cache()
        restored = 0
        restored_rows = set()
        for row, orig in list(rem.items()):
            ct = g.read_i32(row + TRI_CONSUME_TYPE)
            if ct == self.NO_CONSUME_MARK:
                if g.write_i32(row + TRI_CONSUME_TYPE, orig):
                    restored += 1
            restored_rows.add(row)
        rem.clear()
        if lists:
            for it in self._iter_list_items(lists):
                row = g.read_u64(it + I_ROWDATA)
                if not row or row in restored_rows:
                    continue
                restored_rows.add(row)
                if g.read_i32(row + TRI_CONSUME_TYPE) == self.NO_CONSUME_MARK:
                    if g.write_i32(row + TRI_CONSUME_TYPE, 0):
                        restored += 1
        return restored

    # ------------------------------------------------------------ 潜能（两个字段都做）
    # ① InheritData.talentPoint：角色天赋/潜能加点（GetInheritTalentPoint 读取链）
    # ② RCGamePlayManager.ownedGP：全局潜能点（可能被 MagicNum 异或）
    def inherit_data(self, mgr=None):
        mgr = mgr or self.play_manager()
        if not mgr:
            return 0
        sd = self.g.read_u64(mgr + PM_SAVEDATA)
        if not sd:
            return 0
        return self.g.read_u64(sd + SD_INHERIT) or 0

    def read_talent_point(self, mgr=None) -> int | None:
        inh = self.inherit_data(mgr)
        if not inh:
            return None
        return self.g.read_i32(inh + INHERIT_TALENTPOINT)

    def write_talent_point(self, value, mgr=None) -> bool:
        """talentPoint 明文（AddTalentPoint 就是 add [rax+0x10], ebp），直接写。"""
        inh = self.inherit_data(mgr)
        if not inh:
            return False
        self.g.write_i32(inh + INHERIT_TALENTPOINT, value)
        return self.g.read_i32(inh + INHERIT_TALENTPOINT) == value

    def read_owned_gp(self, mgr=None) -> int | None:
        mgr = mgr or self.play_manager()
        if not mgr:
            return None
        raw = self.g.read_u32(mgr + PM_OWNED_GP)
        if raw is None:
            return None
        # set_ownedGP 会把值 ^MagicNum 后存（受全局开关控制），两种都试
        plain = raw if raw < 0x8000_0000 else raw ^ MAGIC
        if plain <= 1_000_000:
            return plain
        alt = raw ^ MAGIC
        return alt if alt <= 1_000_000 else None

    def write_owned_gp(self, value, mgr=None) -> bool:
        """ownedGP 写入：先明文→读回校验→不符再按异或写（复用 write_field 思路）。"""
        mgr = mgr or self.play_manager()
        if not mgr:
            return False
        cur = self.read_owned_gp(mgr)
        if cur == value:
            return True
        self.g.write_i32(mgr + PM_OWNED_GP, value)
        got = self.g.read_u32(mgr + PM_OWNED_GP)
        if got is not None and got == (value & 0xFFFFFFFF):
            return True
        enc = (value ^ MAGIC) & 0xFFFFFFFF
        self.g.write_u32(mgr + PM_OWNED_GP, enc)
        got = self.g.read_u32(mgr + PM_OWNED_GP)
        if got == enc:
            return True
        # 两种都不对：说明读回校验口径不同，放弃（不硬写坏值）
        return False

    # ---- 潜能密钥（面板值）的真正来源 -------------------------------------
    # 反汇编证据（1.0.7.30）：
    #   UIuiunitgene.RefreshGenePoint(0x10451F0) -> RCGamePlayManager.GetGenePoint
    #   GetGenePoint(0xB59C30)   = Mathf.Max(0, GetTotalGenePoint() - char.costGenePoint)
    #   GetTotalGenePoint(0xB59AB0)
    #        = Mathf.Min( 配置上限, talentPoint + TableRowUnitExp[playerLevel].GetTalentPoint() )
    # 实测（2026-10-30，第四章存档）：
    #   playerLevel=43 -> 表给 425；talentPoint=0（inheritData 为空）；
    #   各角色 costGenePoint=440（已花费）→ 面板 = Max(0, 425-440) = 0  ← 就是"一直归零"
    # 所以要让面板有数，必须把"已花费"降下来（而不是只写 talentPoint）。
    def characters(self, mgr=None):
        """返回 [(char_addr, unitId, costGenePoint), ...]"""
        mgr = mgr or self.play_manager()
        if not mgr:
            return []
        dic = self.g.read_u64(mgr + PM_DIC_CHAR)
        if not dic:
            return []
        entries = self.g.read_u64(dic + 0x18)
        count = self.g.read_i32(dic + 0x20)
        if not entries or not count or count > 5000:
            return []
        out = []
        for i in range(count):
            base = entries + 0x20 + i * 24       # hash(4)+next(4)+key(4)+pad(4)+value(8)
            h = self.g.read_i32(base)
            if h is None or h < 0:
                continue
            ch = self.g.read_u64(base + 16)
            if not ch:
                continue
            out.append((ch, self.g.read_i32(ch + CH_UNITID),
                        self.g.read_i32(ch + CH_COST_GENE)))
        return out

    def reset_gene_cost(self, mgr=None, value=0):
        """把每个角色的 costGenePoint 写成 value（默认 0 = 退还所有已花费潜能）。

        这是让「潜能密钥」面板不再为 0 的关键：面板值 = 总潜能 - 已花费。
        返回 (改动角色数, 明细[(unitId, 原值, 新值)])。
        """
        n = 0
        detail = []
        for ch, uid, cost in self.characters(mgr):
            if cost is None or cost == value:
                continue
            if self.g.write_i32(ch + CH_COST_GENE, value):
                n += 1
                detail.append((uid, cost, value))
        return n, detail

    def gene_point_preview(self, mgr=None, row_talent=0):
        """按公式预览面板值（不写内存），便于自检。"""
        mgr = mgr or self.play_manager()
        if not mgr:
            return None
        tp = self.read_talent_point(mgr) or 0
        total = tp + row_talent
        out = []
        for ch, uid, cost in self.characters(mgr):
            out.append((uid, cost, max(0, total - (cost or 0))))
        return out


# ====================================================================== 后台冻结线程
class Freezer:
    """后台线程：周期性把我方单位的资源拉满。

    flags: hp / ap / sp / ep / unhurt 五个开关
    values: {"ap": 99, "sp": 999, "ep": 999}
    """

    def __init__(self, trainer: Trainer, hp=True, ap=True, sp=True, ep=True,
                 unhurt=False, ap_value=99, sp_value=999, ep_value=999, interval=0.06):
        self.t = trainer
        self.hp, self.ap, self.sp, self.ep, self.unhurt = hp, ap, sp, ep, unhurt
        self.vals = {"ap": ap_value, "sp": sp_value, "ep": ep_value}
        self.interval = interval
        self._stop = threading.Event()
        self._thread = None
        self.last = {}          # 最近一次读取到的我方单位状态
        self.writes = 0
        self.errors = 0
        self.running = False

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        self.running = True

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        self.running = False

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.apply_once()
            except Exception:
                self.errors += 1
            self._stop.wait(self.interval)

    def apply_once(self):
        mgr = self.t.manager()
        if not mgr:
            self.last = {}
            return
        if self.unhurt:
            self.t.g.write(mgr + MGR_UNHURT, b"\x01")
        state = {}
        for u in self.t.player_units():
            if not u:
                continue
            if self.hp and u.maxhp:
                self.t.write_field(u.ud, U_HP, u.maxhp, u.maxhp)
                self.writes += 1
            if self.ap and u.maxap:
                self.t.write_field(u.ud, U_AP, self.vals["ap"], self.vals["ap"])
                self.writes += 1
            if self.sp and u.maxsp:
                self.t.write_field(u.ud, U_SP, self.vals["sp"], self.vals["sp"])
                self.writes += 1
            if self.ep:
                self.t.write_field(u.ud, U_EP, self.vals["ep"], self.vals["ep"])
                self.writes += 1
            state[u.table] = (u.hp, u.maxhp, u.ap, u.sp, u.ep, u.dead)
        self.last = state
