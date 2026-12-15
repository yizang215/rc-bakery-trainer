"""Reverse Collapse: Code Name Bakery —— 图形界面修改器

特点：
  * 纯外部内存读写（ctypes），**不注入进程、不修改游戏任何文件**；
  * 关掉本程序即恢复原样，游戏重开也不会留下任何痕迹；
  * 数值直接取自游戏自身对象（IL2CPP），与游戏 UI 同步显示。

用法：双击 启动修改器.bat
"""
from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from engine import (Game, load_class_cache, save_class_cache, classes_look_complete,
                    U_HP, U_AP, U_SP, U_EP, U_MAXHP, U_MAXAP, U_MAXSP, U_TABLEID,
                    B_ISDEAD, I_NUM, I_ITEMID)
from cheats import Trainer

APP_TITLE = "Reverse Collapse 修改器  v1.13"
GAME_EXE = "ReverseCollapse.exe"

PM_LIST_BAG = 0x88
PM_LIST_DEPOT = 0x90
PM_LIST_TEMP_BAG = 0xA0
PM_LIST_MATERIAL = 0xA8

ITEM_TARGET = 99

user32 = ctypes.WinDLL("user32", use_last_error=True)
VK = {"F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73, "F5": 0x74,
      "F6": 0x75, "F7": 0x76, "F8": 0x77, "F9": 0x78, "F10": 0x79}


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p),
                ("message", ctypes.c_uint),
                ("wParam", ctypes.c_size_t),
                ("lParam", ctypes.c_ssize_t),
                ("time", ctypes.c_uint),
                ("pt", ctypes.c_long * 2)]


user32.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
user32.RegisterHotKey.restype = ctypes.c_int
user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
user32.GetMessageW.restype = ctypes.c_int


class HotkeyPoller:
    """全局热键：用 RegisterHotKey + 消息循环，短按也不会漏。"""

    WM_HOTKEY = 0x0312

    def __init__(self, names=("F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10")):
        self.names = list(names)
        self._q = []
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        time.sleep(0.05)

    def _run(self):
        MOD_NOREPEAT = 0x4000
        ids = {}
        for i, name in enumerate(self.names, start=1):
            vk = VK.get(name)
            if vk and user32.RegisterHotKey(None, i, MOD_NOREPEAT, vk):
                ids[i] = name
        if not ids:
            return
        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == self.WM_HOTKEY:
                name = ids.get(int(msg.wParam))
                if name:
                    with self._lock:
                        self._q.append(name)

    def pressed(self):
        with self._lock:
            out, self._q = self._q, []
        return out


class TrainerApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("880x730")
        self.root.minsize(780, 650)
        self.root.attributes("-topmost", False)   # 默认不置顶

        self.q = queue.Queue()
        self.stop_evt = threading.Event()
        self.game = None
        self.trainer = None
        self.classes = {}
        self.log_lines = []
        self.max_seen = {}       # ud_addr -> {"hp","ap","sp","ep"} 历史最大值（游戏自己的上限）
        self.ep_max = {}         # ud_addr -> EP 上限（普通角色为 0）
        self._immune_remember = {}    # ud_addr -> (原Def, 原Armor)，关闭 F1 时还原
        self._immune_writes = 0
        self._maxap_remember = {}     # ud_addr -> 原MaxAp
        self._maxap_writes = 0
        self._atk_remember = {}       # ud_addr -> 原Atk
        self._atk_writes = 0
        self._hit_remember = {}       # ud_addr -> 原Hit
        self._hit_writes = 0
        self._crit_remember = {}      # ud_addr -> 原Critical
        self._crit_writes = 0
        self.hotkeys = HotkeyPoller()

        self.var_hp = tk.BooleanVar(value=True)
        self.var_ap = tk.BooleanVar(value=True)
        self.var_ep = tk.BooleanVar(value=True)
        self.var_item = tk.BooleanVar(value=True)
        self.var_cd = tk.BooleanVar(value=True)
        self.var_potential_on = tk.BooleanVar(value=False)   # 潜能密钥总开关（唯一默认不勾选）
        self.var_potential = tk.IntVar(value=99)             # 锁到该值
        self.var_maxap_on = tk.BooleanVar(value=True)
        self.var_maxap_val = tk.StringVar(value="30")
        self.var_atk_on = tk.BooleanVar(value=True)
        self.var_atk_mode = tk.StringVar(value="攻击倍数")
        self.var_atk_val = tk.StringVar(value="5")
        self.var_hit_on = tk.BooleanVar(value=True)
        self.var_hit_val = tk.StringVar(value="999")
        self.var_crit_on = tk.BooleanVar(value=True)
        self.var_crit_val = tk.StringVar(value="100")
        self.var_item_margin = tk.IntVar(value=20)           # 道具锁 maxCarry - margin
        self.var_item_fillzero = tk.BooleanVar(value=True)   # 把已被清零的格子补回来
        self._item_max_raised_logged = False                 # 抬高上限只提示一次
        self._gene_no_inherit_logged = False                 # InheritData 缺失只提示一次
        self.var_top = tk.BooleanVar(value=False)

        self._build_ui()
        threading.Thread(target=self._loop, daemon=True).start()
        self.root.after(120, self._drain)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------------------------------------------------------------- UI
    def _build_ui(self):
        pad = dict(padx=10, pady=4)
        top = ttk.Frame(self.root)
        top.pack(fill="x", **pad)
        self.lbl_status = ttk.Label(top, text="状态：未连接",
                                    font=("Microsoft YaHei UI", 11, "bold"))
        self.lbl_status.pack(anchor="w")
        self.lbl_detail = ttk.Label(top, text="请先启动游戏，本程序会自动连接。",
                                    font=("Microsoft YaHei UI", 9), foreground="#555")
        self.lbl_detail.pack(anchor="w", pady=(2, 0))

        box = ttk.LabelFrame(self.root, text=" 修改开关（方括号内是全局热键，游戏里可直接按） ")
        box.pack(fill="x", **pad)
        ttk.Checkbutton(box, text="① 我方免伤 —— 防御/护甲拉满 + 存活血量守护（已删除复活）   [F1]",
                        variable=self.var_hp).pack(anchor="w", pady=3)
        ttk.Checkbutton(box, text="② 无限行动力 —— AP 用掉立刻补回（移动 / 攻击不再受限）   [F2]",
                        variable=self.var_ap).pack(anchor="w", pady=3)
        ttk.Checkbutton(box, text="③ 技能不消耗能量 —— SP / EP 用掉立刻补回   [F3]",
                        variable=self.var_ep).pack(anchor="w", pady=3)
        itm = ttk.Frame(box)
        itm.pack(anchor="w", pady=3, fill="x")
        ttk.Checkbutton(itm, text="④ 道具无限制 —— 战斗使用零消耗（含 1 格上限/经典模式）+ 数量补齐 + 防归零   [F4]",
                        variable=self.var_item).pack(side="left")
        ttk.Label(itm, text="  仓库/材料余量").pack(side="left", padx=(8, 2))
        ttk.Spinbox(itm, from_=0, to=90, width=4,
                    textvariable=self.var_item_margin).pack(side="left")
        ttk.Checkbutton(itm, text="补回已归零的格子",
                        variable=self.var_item_fillzero).pack(side="left", padx=(8, 0))
        ttk.Checkbutton(box, text="⑤ 技能无冷却 —— 把技能剩余冷却清零（每 60ms 复查，冷却一出现就清）   [F5]",
                        variable=self.var_cd).pack(anchor="w", pady=3)
        ttk.Checkbutton(box, text="⑥ 潜能密钥 —— 退还「已花费潜能」（面板立即有数）   [F6]",
                        variable=self.var_potential_on).pack(anchor="w", pady=3)

        map_row = ttk.Frame(box)
        map_row.pack(anchor="w", pady=3, fill="x")
        ttk.Checkbutton(map_row, text="⑦ 最大行动力 —— 修改我方单位行动力上限   [F7]",
                        variable=self.var_maxap_on).pack(side="left")
        ttk.Label(map_row, text="  目标上限").pack(side="left", padx=(8, 2))
        ttk.Spinbox(map_row, from_=1, to=999, width=5,
                    textvariable=self.var_maxap_val).pack(side="left")

        atk_row = ttk.Frame(box)
        atk_row.pack(anchor="w", pady=3, fill="x")
        ttk.Checkbutton(atk_row, text="⑧ 攻击强化 —— 修改我方单位攻击力   [F8]",
                        variable=self.var_atk_on).pack(side="left")
        cmb = ttk.Combobox(atk_row, values=("攻击倍数", "固定攻击"), width=8,
                           state="readonly", textvariable=self.var_atk_mode)
        cmb.pack(side="left", padx=(10, 4))
        cmb.bind("<<ComboboxSelected>>", self._on_atk_mode_changed)
        ttk.Spinbox(atk_row, from_=1, to=999999, width=7,
                    textvariable=self.var_atk_val).pack(side="left")

        hc_row = ttk.Frame(box)
        hc_row.pack(anchor="w", pady=3, fill="x")
        ttk.Checkbutton(hc_row, text="⑨ 命中率   [F9]",
                        variable=self.var_hit_on).pack(side="left")
        ttk.Spinbox(hc_row, from_=1, to=9999, width=6,
                    textvariable=self.var_hit_val).pack(side="left", padx=(4, 16))
        ttk.Checkbutton(hc_row, text="⑩ 暴击率   [F10]",
                        variable=self.var_crit_on).pack(side="left")
        ttk.Spinbox(hc_row, from_=1, to=999, width=5,
                    textvariable=self.var_crit_val).pack(side="left", padx=(4, 0))

        mid = ttk.LabelFrame(self.root, text=" 我方单位实时状态 ")
        mid.pack(fill="both", expand=True, **pad)
        cols = ("table", "hp", "ap", "sp", "ep", "atk", "hc", "state")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", height=7)
        for c, t, w in (("table", "单位", 100), ("hp", "HP", 110), ("ap", "AP", 90),
                        ("sp", "SP", 90), ("ep", "EP", 65), ("atk", "ATK", 75),
                        ("hc", "命中/暴击", 95), ("state", "状态", 70)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="center")
        self.tree.pack(fill="both", expand=True, padx=6, pady=6)
        self.tree.tag_configure("odd", background="#f4f6f8")

        act = ttk.Frame(self.root)
        act.pack(fill="x", **pad)
        ttk.Button(act, text="重新连接", command=self._reconnect).pack(side="left", padx=(0, 6))
        ttk.Button(act, text="一键备份存档", command=self._backup_save).pack(side="left", padx=(0, 6))
        ttk.Button(act, text="打开备份目录", command=self._open_backup).pack(side="left", padx=(0, 6))
        ttk.Checkbutton(act, text="窗口置顶", variable=self.var_top,
                        command=self._apply_topmost).pack(side="right")

        logf = ttk.LabelFrame(self.root, text=" 日志 ")
        logf.pack(fill="both", **pad)
        self.txt = tk.Text(logf, height=8, wrap="word", font=("Consolas", 9))
        self.txt.pack(fill="both", expand=True, padx=6, pady=6)
        self.txt.configure(state="disabled")

    def _apply_topmost(self):
        self.root.attributes("-topmost", bool(self.var_top.get()))

    def _log(self, msg):
        self.q.put(("log", msg))

    def _drain(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    ts = time.strftime("%H:%M:%S")
                    self.log_lines = (self.log_lines + [f"[{ts}] {payload}"])[-300:]
                    self.txt.configure(state="normal")
                    self.txt.insert("end", f"[{ts}] {payload}\n")
                    self.txt.see("end")
                    self.txt.configure(state="disabled")
                elif kind == "status":
                    st, detail = payload
                    self.lbl_status.configure(text=f"状态：{st}")
                    self.lbl_detail.configure(text=detail)
                elif kind == "units":
                    self._refresh_tree(payload)
        except queue.Empty:
            pass
        self.root.after(150, self._drain)

    def _refresh_tree(self, rows):
        items = self.tree.get_children()
        if len(items) != len(rows):
            for i in items:
                self.tree.delete(i)
            items = []
        for i, r in enumerate(rows):
            vals = (r["name"], r["hp"], r["ap"], r["sp"], r["ep"], r["atk"], r["hc"], r["state"])
            if i < len(items):
                self.tree.item(items[i], values=vals)
            else:
                self.tree.insert("", "end", values=vals, tags=("odd",) if i % 2 else ())

    # ---------------------------------------------------------------- 按钮
    def _reconnect(self):
        self.classes = {}
        self.trainer = None
        self.max_seen.clear()
        self.ep_max.clear()
        self._item_max_raised_logged = False
        self._gene_no_inherit_logged = False
        self._immune_writes = 0
        self._immune_remember.clear()
        self._maxap_writes = 0
        self._maxap_remember.clear()
        self._atk_writes = 0
        self._atk_remember.clear()
        self._hit_writes = 0
        self._hit_remember.clear()
        self._crit_writes = 0
        self._crit_remember.clear()
        if self.game:
            try:
                self.game.close()
            except Exception:
                pass
        self.game = None
        self._log("手动重新连接…")

    def _backup_save(self):
        import subprocess
        ps = os.path.abspath(os.path.join(HERE, "..", "backup", "BACKUP-存档备份.ps1"))
        if not os.path.exists(ps):
            messagebox.showerror("找不到备份脚本", ps)
            return
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps],
                         creationflags=0x08000000)   # CREATE_NO_WINDOW
        self._log("已启动存档备份脚本")

    def _open_backup(self):
        os.startfile(os.path.abspath(os.path.join(HERE, "..", "backup")))

    def _on_close(self):
        self.stop_evt.set()
        try:
            if self.trainer:
                n = self.trainer.restore_stats_from_table(remember=self._immune_remember)
                if n:
                    print(f"[exit] 已还原 {n} 个单位的 防御/护甲")
                n_ap = self.trainer.restore_maxap(remember=self._maxap_remember)
                if n_ap:
                    print(f"[exit] 已还原 {n_ap} 个单位的最大行动力")
                n_atk = self.trainer.restore_attack(remember=self._atk_remember)
                if n_atk:
                    print(f"[exit] 已还原 {n_atk} 个单位的攻击力")
                n_hit = self.trainer.restore_hit(remember=self._hit_remember)
                if n_hit:
                    print(f"[exit] 已还原 {n_hit} 个单位的命中率")
                n_crit = self.trainer.restore_crit(remember=self._crit_remember)
                if n_crit:
                    print(f"[exit] 已还原 {n_crit} 个单位的暴击率")
                n_nc = self.trainer.restore_no_consume(self._item_lists())
                if n_nc:
                    print(f"[exit] 已还原 {n_nc} 种道具的正常消耗")
        except Exception:
            pass
        try:
            if self.game:
                self.game.close()
        except Exception:
            pass
        self.root.destroy()

    # ---------------------------------------------------------------- 后台
    def _status(self, st, detail=""):
        self.q.put(("status", (st, detail)))

    def _loop(self):
        while not self.stop_evt.is_set():
            try:
                if not self.game:
                    self._connect()
                    continue
                self._tick()
            except Exception as e:
                self._log(f"异常：{type(e).__name__}: {e}")
                try:
                    if self.game:
                        self.game.close()
                except Exception:
                    pass
                self.game = None
                self.trainer = None
                self._status("连接断开", "正在尝试重新连接…")
                time.sleep(2)
            time.sleep(0.06)

    def _connect(self):
        try:
            g = Game(GAME_EXE)
        except Exception:
            self._status("等待游戏", "没找到 ReverseCollapse.exe —— 请先启动游戏，本程序会自动连接")
            time.sleep(1.2)
            return
        self.game = g
        self._log(f"已连接游戏进程 PID={g.pid}")
        key = g.process_key()
        cached = load_class_cache(key)
        if cached:
            self.classes = cached
            self._log(f"命中类型缓存（{len(cached)} 个类型）")
        else:
            self._status("正在初始化", "正在扫描游戏内存定位类型（约 10~20 秒），请稍候…")
            self._log("开始扫描游戏内存，定位 RCGame 类型…")
            snap = g.snapshot()
            self.classes = snap.discover_all_classes()
            del snap
            # 关键：不完整的表既不能用、也不能缓存（否则同一局游戏内永远坏着）
            ok, why = classes_look_complete(self.classes)
            if not ok:
                self._log(f"类型表不完整（{why}）——游戏可能还没加载完，稍后自动重试")
                self._status("等待游戏初始化",
                             "游戏内存还没就绪（通常是刚启动还没进游戏），"
                             "本程序会在几秒后自动重试，无需手动操作。")
                try:
                    g.close()
                except Exception:
                    pass
                self.game = None
                self.classes = {}
                time.sleep(4)
                return
            save_class_cache(key, self.classes)
            self._log(f"扫描完成，共 {len(self.classes)} 个类型")
        self.trainer = Trainer(g, self.classes)

    def _tick(self):
        g, tr = self.game, self.trainer
        if not g or not tr:
            return
        for hk in self.hotkeys.pressed():
            self._toggle_by_hotkey(hk)
        if not self.var_item.get():
            tr.reset_item_tracking()
            rst_nc = tr.restore_no_consume(self._item_lists())
            if rst_nc:
                self._log(f"F4 已关闭：{rst_nc} 种道具已恢复正常消耗")

        mgr = tr.manager()
        if not mgr:
            self._status("未进入战斗",
                         "HP / AP 修改需要进入战斗后生效；道具修改在整备/菜单界面同样有效。")
            if self.var_item.get():
                self._apply_items()
            return

        rnd = tr.battle_round(mgr)
        units = tr.player_units()
        if not units:
            # 主菜单 / 整备界面时也会存在管理器实例（回合 0、没有单位），此时不能说"战斗中"
            self._status("等待进入战斗",
                         "已连接游戏，但还没进入关卡 —— 读取存档进入战斗后 HP / AP 修改才会生效"
                         "（道具修改现在就可以用）。")
            self.q.put(("units", []))
            if self.var_item.get():
                self._apply_items()
            return
        if not self.var_hp.get():
            if self._immune_writes:
                rst = tr.restore_stats_from_table(remember=self._immune_remember)
                self._immune_writes = 0
                self._immune_remember.clear()
            else:
                rst = tr.restore_stats_from_table(units=units, remember=self._immune_remember)
            if rst:
                self._log(f"F1 已关闭：{rst} 个单位的 防御/护甲 已还原为正常值")

        if self.var_maxap_on.get():
            tgt_ap = self._maxap_target()
            w_ap = tr.apply_maxap(units, self._maxap_remember, tgt_ap)
            if w_ap:
                self._maxap_writes += w_ap
                for u in units:
                    self.max_seen.setdefault(u.ud, {"hp": 0, "ap": 0, "sp": 0, "ep": 0})["ap"] = tgt_ap
                self._log(f"最大行动力已设为 {tgt_ap}：{w_ap} 个单位")
        else:
            if self._maxap_writes:
                rst_ap = tr.restore_maxap(remember=self._maxap_remember)
                self._maxap_writes = 0
                self._maxap_remember.clear()
            else:
                rst_ap = tr.restore_maxap(units=units, remember=self._maxap_remember)
            if rst_ap:
                for u in units:
                    if u.ud in self.max_seen:
                        self.max_seen[u.ud]["ap"] = 0
                self._log(f"F7 已关闭：{rst_ap} 个单位的最大行动力已还原")

        if self.var_atk_on.get():
            atk_mode, atk_val = self._atk_params()
            w_atk = tr.apply_attack(units, self._atk_remember, mode=atk_mode, value=atk_val)
            if w_atk:
                self._atk_writes += w_atk
                desc = f"{atk_val:g} 倍" if atk_mode == "mult" else f"固定 {int(round(atk_val))}"
                self._log(f"攻击强化已生效（{desc}）：{w_atk} 个单位")
        else:
            if self._atk_writes:
                rst_atk = tr.restore_attack(remember=self._atk_remember)
                self._atk_writes = 0
                self._atk_remember.clear()
            else:
                rst_atk = tr.restore_attack(units=units, remember=self._atk_remember)
            if rst_atk:
                self._log(f"F8 已关闭：{rst_atk} 个单位的攻击力已还原")

        if self.var_hit_on.get():
            tgt_hit = self._hit_target()
            w_hit = tr.apply_hit(units, self._hit_remember, tgt_hit)
            if w_hit:
                self._hit_writes += w_hit
                self._log(f"命中率已设为 {tgt_hit}%：{w_hit} 个单位")
        else:
            if self._hit_writes:
                rst_hit = tr.restore_hit(remember=self._hit_remember)
                self._hit_writes = 0
                self._hit_remember.clear()
            else:
                rst_hit = tr.restore_hit(units=units, remember=self._hit_remember)
            if rst_hit:
                self._log(f"F9 已关闭：{rst_hit} 个单位的命中率已还原")

        if self.var_crit_on.get():
            tgt_crit = self._crit_target()
            w_crit = tr.apply_crit(units, self._crit_remember, tgt_crit)
            if w_crit:
                self._crit_writes += w_crit
                self._log(f"暴击率已设为 {tgt_crit}%：{w_crit} 个单位")
        else:
            if self._crit_writes:
                rst_crit = tr.restore_crit(remember=self._crit_remember)
                self._crit_writes = 0
                self._crit_remember.clear()
            else:
                rst_crit = tr.restore_crit(units=units, remember=self._crit_remember)
            if rst_crit:
                self._log(f"F10 已关闭：{rst_crit} 个单位的暴击率已还原")

        extra = "；免伤生效中" if self.var_hp.get() else ""
        self._status(f"战斗中 · 第 {rnd} 回合",
                     f"我方单位 {len(units)} 个（修改已生效{extra}）")
        rows = []
        for u in units:
            key = u.ud
            m = self.max_seen.setdefault(key, {"hp": 0, "ap": 0, "sp": 0, "ep": 0})
            # 记录游戏自己给出的最大值：回合开始时游戏会把资源补满，据此学到真实上限，
            # 之后任何消耗都补回该上限 —— 界面数字保持自然。
            for name, val in (("hp", u.hp), ("ap", u.ap), ("sp", u.sp), ("ep", u.ep)):
                if val and 0 < val < 100_000_000 and val > m[name]:
                    m[name] = val
            if key not in self.ep_max:
                self.ep_max[key] = self._read_ep_max(u.ub)
            target_hp = max(u.maxhp or 0, m["hp"])

            if self.var_hp.get():
                # ① 免伤（只写我方 UnitData 数据字段，绝不碰敌人）：防御 / 护甲 拉满
                w, _ = tr.apply_immune_stats([u], self._immune_remember, on=True)
                self._immune_writes += w
                # ② 血量守护：只在**存活**单位身上补满，绝不再写死亡标记、不再复活
                if u.dead == 0 and u.maxhp and (u.hp < target_hp or u.hp > max(2000, target_hp * 20)):
                    tr.write_field(u.ud, U_HP, target_hp, target_hp)
                    u.hp = target_hp
            if self.var_ap.get():
                target = max(u.maxap or 0, m["ap"])
                if target and u.ap > max(2000, target * 20):
                    tr.write_field(u.ud, U_AP, target, target)
                    u.ap = target
                if target and u.ap < target:
                    tr.write_field(u.ud, U_AP, target, target)
                    u.ap = target
            if self.var_ep.get():
                target_sp = max(u.maxsp or 0, m["sp"])
                if target_sp and u.sp > max(5000, target_sp * 20):
                    tr.write_field(u.ud, U_SP, target_sp, target_sp)
                    u.sp = target_sp
                if target_sp and u.sp < target_sp:
                    tr.write_field(u.ud, U_SP, target_sp, target_sp)
                    u.sp = target_sp
                epmx = self.ep_max.get(key, 0)
                if epmx and u.ep < epmx:
                    tr.write_field(u.ud, U_EP, epmx, epmx)
                    u.ep = epmx

            rows.append({"name": f"单位 {u.table}",
                         "hp": f"{u.hp}/{u.maxhp}",
                         "ap": f"{u.ap}/{max(u.maxap or 0, m['ap'])}",
                         "sp": f"{u.sp}/{max(u.maxsp or 0, m['sp'])}",
                         "ep": str(u.ep) if self.ep_max.get(key) else "—",
                         "atk": str(tr.unit_total_atk(u)),
                         "hc": f"{tr.unit_total_hit(u)}/{tr.unit_total_crit(u)}",
                         "state": "阵亡" if u.dead else "存活"})
        self.q.put(("units", rows))
        if self.var_cd.get():
            n, nu = tr.clear_cooldowns(units)
            if n:
                self._log(f"技能冷却已清零：{n} 条（涉及 {nu} 个单位）")
        if self.var_item.get():
            self._apply_items()
        if self.var_potential_on.get():
            self._apply_potential()

    # ---------------------------------------------------------------- 道具
    def _item_margin(self) -> int:
        """Spinbox 清空或输非法字符时安全取仓库/材料余量（默认 20，范围 0~90）。"""
        try:
            v = int(str(self.var_item_margin.get()).strip() or 20)
        except Exception:
            v = 20
        return max(0, min(90, v))

    def _item_lists(self):
        """读取 RCGamePlayManager 的背包/仓库/临时包/材料列表。"""
        g = self.game
        tr = self.trainer
        if not g or not tr:
            return []
        pm = tr.play_manager()
        if not pm:
            return []
        return [(g.read_u64(pm + off), label) for off, label in
                ((PM_LIST_BAG, "背包"), (PM_LIST_DEPOT, "仓库"),
                 (PM_LIST_TEMP_BAG, "临时包"), (PM_LIST_MATERIAL, "材料"))]

    def _apply_items(self):
        """道具锁数量（v1.12）：战斗使用零消耗（consume_type=2）+ 抬高上限 + 高水位/携带上限补齐。"""
        g = self.game
        tr = self.trainer
        if not g or not tr:
            return
        lists = self._item_lists()
        if not lists:
            return
        margin = self._item_margin()
        try:
            # ① 先开启战斗使用零消耗（consume_type=2，防 1 格上限删格/经典模式扣减）
            nc = tr.apply_no_consume(lists)
            # ② 抬高全局堆叠上限：消除"拾取归零"
            raised = tr.raise_item_maximum()
            # ③ 再按高水位与容器类型补齐（覆盖合成/整备等非 EndUseItem 消耗）
            n, _detail = tr.lock_items(
                lists, margin=margin,
                fill_zero=self.var_item_fillzero.get())
        except Exception as e:
            self._log(f"道具锁定异常：{type(e).__name__}: {e}")
            return
        if nc:
            self._log(f"战斗道具零消耗已启用：{nc} 种道具（不再扣减/删格）")
        if raised and not self._item_max_raised_logged:
            self._item_max_raised_logged = True
            self._log(f"全局堆叠上限已抬高到 {tr.ITEM_MAX_RAISE}"
                      "（这是修复「拾取归零」的关键）")
        if n:
            self._log(f"道具已补齐：{n} 个格子（背包/临时包按高水位/携带上限，仓库/材料按 99-{margin}）")

    # ---------------------------------------------------------------- 潜能密钥
    def _potential_target(self) -> int:
        """Spinbox 可能给出空串/非法值，这里安全取值（默认 99）。"""
        try:
            v = int(str(self.var_potential.get()).strip() or 99)
        except Exception:
            v = 99
        return max(1, min(9999, v))

    def _apply_potential(self):
        """潜能密钥（v1.7）：真正让面板有数的是把「已花费」清零。

        面板值 = Max(0, Min(配置上限, talentPoint + 等级表潜能) - costGenePoint)
        实测第四章存档：等级 43 表给 425，costGenePoint=440 → 面板恒为 0。
        所以：① 每个角色 costGenePoint 清 0（关键）；② inheritData 存在时再补 talentPoint。
        """
        tr = self.trainer
        if not tr or not self.game:
            return
        target = self._potential_target()
        n, _detail = tr.reset_gene_cost()
        if n:
            self._log(f"潜能「已花费」已清零：{n} 个角色（面板会显示当前可用的全部潜能）")
        inh = tr.inherit_data()
        if not inh:
            if not self._gene_no_inherit_logged:
                self._gene_no_inherit_logged = True
                self._log("提示：本存档还没有 InheritData（继承潜能容器），只做了"
                          "「已花费清零」；面板数值 = 当前等级表给的总量（等级 43 时为 425）。")
            return
        tp = tr.read_talent_point()
        if tp is not None and tp < target:
            if tr.write_talent_point(target):
                self._log(f"潜能加点 talentPoint：{tp} → {target}")

    # ---------------------------------------------------------------- 杂项
    @staticmethod
    def _dict_int_int(g, dic, maxn=400):
        """读 IL2CPP 的 Dictionary<int,int> -> [(k, v), ...]"""
        if not dic:
            return []
        entries = g.read_u64(dic + 0x18)
        count = g.read_i32(dic + 0x20)
        if not entries or not count or count > maxn:
            return []
        out = []
        for i in range(count):
            raw = g.read(entries + 0x20 + i * 16, 16)
            if not raw:
                break
            h = int.from_bytes(raw[0:4], "little", signed=True)
            k = int.from_bytes(raw[8:12], "little", signed=True)
            v = int.from_bytes(raw[12:16], "little", signed=True)
            if h >= 0:
                out.append((k, v))
        return out

    def _read_ep_max(self, ub) -> int:
        """RCGame.UnitBattle.GetMaxEp() == skillData.GetAttrValue(0x4E)。"""
        try:
            g = self.game
            sk = g.read_u64(ub + 0x48)
            if not sk:
                return 0
            dic = g.read_u64(sk + 0x30)
            for k, v in self._dict_int_int(g, dic):
                if k == 0x4E:
                    return max(0, v)
        except Exception:
            pass
        return 0

    def _on_atk_mode_changed(self, _evt=None):
        mode = self.var_atk_mode.get()
        cur = str(self.var_atk_val.get()).strip()
        if mode == "固定攻击" and cur in ("", "5"):
            self.var_atk_val.set("500")
        elif mode == "攻击倍数" and cur in ("", "500"):
            self.var_atk_val.set("5")

    def _maxap_target(self) -> int:
        try:
            v = int(float(str(self.var_maxap_val.get()).strip() or 30))
        except Exception:
            v = 30
        return max(1, min(999, v))

    def _atk_params(self) -> tuple[str, float]:
        mode = "fixed" if self.var_atk_mode.get() == "固定攻击" else "mult"
        try:
            v = float(str(self.var_atk_val.get()).strip() or (500 if mode == "fixed" else 5))
        except Exception:
            v = 500.0 if mode == "fixed" else 5.0
        if mode == "fixed":
            return mode, float(max(1, min(999999, int(round(v)))))
        return mode, max(0.1, min(1000.0, v))

    def _hit_target(self) -> int:
        try:
            v = int(float(str(self.var_hit_val.get()).strip() or 999))
        except Exception:
            v = 999
        return max(1, min(9999, v))

    def _crit_target(self) -> int:
        try:
            v = int(float(str(self.var_crit_val.get()).strip() or 100))
        except Exception:
            v = 100
        return max(1, min(999, v))

    def _toggle_by_hotkey(self, hk):
        mapping = {"F1": (self.var_hp, "人物无敌"),
                   "F2": (self.var_ap, "无限行动力"),
                   "F3": (self.var_ep, "技能不消耗能量"),
                   "F4": (self.var_item, "道具无限制"),
                   "F5": (self.var_cd, "技能无冷却"),
                   "F6": (self.var_potential_on, "潜能密钥"),
                   "F7": (self.var_maxap_on, "最大行动力"),
                   "F8": (self.var_atk_on, "攻击强化"),
                   "F9": (self.var_hit_on, "命中率"),
                   "F10": (self.var_crit_on, "暴击率")}
        var, name = mapping[hk]
        var.set(not var.get())
        self._log(f"热键 {hk}：{name} → {'开' if var.get() else '关'}")


def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista")
    except Exception:
        pass
    TrainerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
