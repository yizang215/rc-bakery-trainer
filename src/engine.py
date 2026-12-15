"""Reverse Collapse: Code Name Bakery —— 外部内存修改引擎（纯 ctypes，不注入、不改游戏文件）。

原理（Unity 2019.4 IL2CPP）：
  1. 一次性把游戏可读内存快照到本地缓冲区；
  2. 在快照里找 "RCGame" 字符串，再找指向它的指针 —— 每个 Il2CppClass 的
     +0x18 就是 namespace 指针，于是得到全部 RCGame 类型；
  3. 用 +0x10 的 name 指针把类名读出来，建立 类名 -> Il2CppClass* 映射；
  4. 对象头 +0x00 指向 Il2CppClass，扫描"等于类指针的 8 字节"即为实例；
  5. 按 dump 得到的字段偏移读写数值。

m_hp/m_ap/m_sp/m_ep/m_forceField 被 RCGameDefine.MagicNum 做了 XOR 混淆（0x13414D1），
本模块自动识别当前是否启用。
"""
from __future__ import annotations

import ctypes
import json
import os
import struct
import time
from ctypes import wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020
PROCESS_VM_OPERATION = 0x0008
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_ACCESS = (PROCESS_VM_READ | PROCESS_VM_WRITE | PROCESS_VM_OPERATION
                  | PROCESS_QUERY_INFORMATION)

MEM_COMMIT = 0x1000
MEM_PRIVATE = 0x20000
MEM_MAPPED = 0x40000
MEM_IMAGE = 0x1000000
PAGE_NOACCESS = 0x01
PAGE_GUARD = 0x100
READABLE = (0x02, 0x04, 0x20, 0x40, 0x80)

TH32CS_SNAPMODULE = 0x00000008
TH32CS_SNAPMODULE32 = 0x00000010


class MEMORY_BASIC_INFORMATION64(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_ulonglong),
        ("AllocationBase", ctypes.c_ulonglong),
        ("AllocationProtect", wintypes.DWORD),
        ("__alignment1", wintypes.DWORD),
        ("RegionSize", ctypes.c_ulonglong),
        ("State", wintypes.DWORD),
        ("Protect", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("__alignment2", wintypes.DWORD),
    ]


class MODULEENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("th32ModuleID", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("GlobcntRef", wintypes.DWORD),
        ("ProccntRef", wintypes.DWORD),
        ("ModBaseAddr", ctypes.c_void_p),
        ("ModBaseSize", wintypes.DWORD),
        ("hModule", wintypes.HMODULE),
        ("szModule", wintypes.WCHAR * 256),
        ("szExePath", wintypes.WCHAR * 260),
    ]


kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
kernel32.WriteProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
kernel32.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                                    ctypes.POINTER(MEMORY_BASIC_INFORMATION64), ctypes.c_size_t]
kernel32.VirtualProtectEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                      wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


TH32CS_SNAPPROCESS = 0x00000002

kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.Module32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
kernel32.Module32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE,
                                     ctypes.POINTER(ctypes.c_ulonglong),
                                     ctypes.POINTER(ctypes.c_ulonglong),
                                     ctypes.POINTER(ctypes.c_ulonglong),
                                     ctypes.POINTER(ctypes.c_ulonglong)]

# ------------------------------------------------ RCGame.UnitData 字段偏移（dump）
U_TABLEID = 0x10
U_ISNPC = 0x14
U_GROUP = 0x20
U_LEVEL = 0x24
U_MAXHP = 0x28
U_MAXAP = 0x2C
U_MAXSP = 0x30
U_ATK = 0x40
U_DEF = 0x44
U_HIT = 0x48
U_CRIT = 0x50
U_HP = 0x80
U_AP = 0x84
U_SP = 0x88
U_EP = 0x8C
U_FORCEFIELD = 0x90
MAGIC = 0x13414D1

# ------------------------------------------------ RCGame.ItemData 字段偏移
I_ID = 0x10
I_ITEMID = 0x14
I_NUM = 0x18
I_ISNEW = 0x1C
I_ISWORK = 0x1D
I_ROWDATA = 0x20          # TableRowItem*（缓存的表行，取 maxcarry 用）

# ------------------------------------------------ RCGame.TableRowItem 字段偏移
# maxcarry = 该道具单格堆叠上限。PileItemToList(RVA 0xB40AF0) 用
# (maxCarry - m_itemNum) 算"还能并入多少"，写满 maxCarry 会让拾取 +1
# 走进"新建堆叠"分支（新建失败 → 界面显示 0/不可用）。
TRI_MAXCARRY = 0x4C
TRI_TYPE = 0x30           # type == 5 表示"不并入"（PileItemToList 遇到就跳过该格）
TRI_CONSUME_TYPE = 0xE4   # consume_type != 0 时 EndUseItem 跳过扣减/删格（==1 隐藏数字，写 2 既不消耗又正常显示数字）

# ------------------------------------------------ RCGamePlayManager 存档链
# GetInheritTalentPoint()(RVA 0xB5A3F0)：
#   manager+0x28 (curSaveData) -> +0x40 (inheritData) -> +0x10 (talentPoint)
PM_SAVEDATA = 0x28
SD_INHERIT = 0x40
INHERIT_TALENTPOINT = 0x10
# ownedGP：manager+0x2A8 是缓存值；set_ownedGP(RVA 0xB7A5A0) 会按
# 全局开关决定是否 XOR MagicNum，所以写入必须走自适应校验。
PM_OWNED_GP = 0x2A8
PM_COST_GP = 0x2A4

# 全局道具堆叠上限缓存：get_itemMaximum()(RVA 0xB78520) 直接返回它，
# 初值 -1 时才从 TableGameConfig 读（默认 999）。AddItem/PileItemToList 用它
# 当 maxCarry —— 抬高它就永远不会出现"clamp 上限算成 0"。
PM_ITEM_MAX = 0x298
PM_DIC_CHAR = 0x60        # Dictionary<int, CharacterData>
CH_COST_GENE = 0x50       # CharacterData.costGenePoint
CH_UNITID = 0x10

# ------------------------------------------------ RCGame.UnitBattle 字段偏移
B_UNITDATA = 0x40
B_ISDEAD = 0x68
B_ROWDATA = 0x168         # TableRowUnitBattle*
B_WEAPON_ROW = 0x178      # UnitBattle.m_tableRowWeapon (TableRowWeapon*)
B_HERO_WEAPON = 0x1D0     # UnitHero 武器属性缓存对象 (+0x18 = 武器攻击)

# ------------------------------------------------ TableRowUnitBattle / 武器偏移
TB_MAXAP = 0x3C
TB_ATK = 0x40
TB_HIT = 0x70
TB_ARMOR = 0x7C
TB_CRIT = 0x80
TB_DEF = 0x88
TW_ATK = 0x30             # TableRowWeapon.atk
TW_HIT = 0x34             # TableRowWeapon.hit
TW_CRIT = 0x50            # TableRowWeapon.critical
HW_ATK = 0x18             # UnitHero 武器缓存攻击
HW_HIT = 0x1C             # UnitHero 武器缓存命中
HW_CRIT = 0x20            # UnitHero 武器缓存暴击

CHUNK = 1 << 22  # 4 MiB

# Il2CppClass 里 name / namespace 指针的位置（Unity 2019 / metadata v24）
CLS_NAME_OFF = 0x10
CLS_NS_OFF = 0x18


def _is_ident(b):
    return b is not None and (0x30 <= b <= 0x39 or 0x41 <= b <= 0x5A
                              or 0x61 <= b <= 0x7A or b == 0x5F)


class Region:
    __slots__ = ("base", "size", "protect", "type")

    def __init__(self, base, size, protect, typ):
        self.base, self.size, self.protect, self.type = base, size, protect, typ

    def __repr__(self):
        return f"<Region 0x{self.base:X}+0x{self.size:X} t=0x{self.type:X}>"


class Game:
    """目标进程句柄 + 基础读写。"""

    def __init__(self, exe_name="ReverseCollapse.exe", verbose=False):
        self.exe_name = exe_name
        self.pid = self._find_pid(exe_name)
        self.h = kernel32.OpenProcess(PROCESS_ACCESS, False, self.pid)
        if not self.h:
            raise OSError(ctypes.get_last_error(),
                          "OpenProcess 失败：请以管理员身份运行，并确认游戏已经启动")
        self.modules = self._list_modules()
        self._regions = None
        if verbose:
            print(f"[engine] pid={self.pid} "
                  f"GameAssembly=0x{(self.module_base('GameAssembly.dll') or 0):X}")

    # ------------------------------------------------------------ 进程/模块
    @staticmethod
    def _find_pid(name):
        """用 Toolhelp 快照找进程（不启动 tasklist，避免 pythonw 下弹出控制台窗口）。"""
        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap == wintypes.HANDLE(-1).value:
            raise ProcessLookupError("进程快照失败")
        try:
            pe = PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(pe)
            ok = kernel32.Process32FirstW(snap, ctypes.byref(pe))
            while ok:
                if pe.szExeFile.lower() == name.lower():
                    return int(pe.th32ProcessID)
                ok = kernel32.Process32NextW(snap, ctypes.byref(pe))
        finally:
            kernel32.CloseHandle(snap)
        raise ProcessLookupError(f"找不到 {name}，请先启动游戏")

    def _list_modules(self):
        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, self.pid)
        mods = {}
        if snap == wintypes.HANDLE(-1).value:
            return mods
        try:
            me = MODULEENTRY32W()
            me.dwSize = ctypes.sizeof(me)
            ok = kernel32.Module32FirstW(snap, ctypes.byref(me))
            while ok:
                mods[me.szModule] = (me.ModBaseAddr, me.ModBaseSize)
                ok = kernel32.Module32NextW(snap, ctypes.byref(me))
        finally:
            kernel32.CloseHandle(snap)
        return mods

    def module_base(self, name):
        v = self.modules.get(name)
        return v[0] if v else None

    def process_key(self):
        """进程身份（创建时间 + 模块基址），用于校验缓存；不启动外部进程。"""
        out = "0"
        try:
            c, e, k, u = (ctypes.c_ulonglong() for _ in range(4))
            if kernel32.GetProcessTimes(self.h, ctypes.byref(c), ctypes.byref(e),
                                       ctypes.byref(k), ctypes.byref(u)):
                out = str(c.value)
        except Exception:
            pass
        return f"{self.pid}:{out}:{(self.module_base('GameAssembly.dll') or 0):X}"

    def close(self):
        if self.h:
            kernel32.CloseHandle(self.h)
            self.h = None

    # ------------------------------------------------------------ 内存读写
    def read(self, addr, size):
        buf = ctypes.create_string_buffer(size)
        got = ctypes.c_size_t(0)
        if not kernel32.ReadProcessMemory(self.h, ctypes.c_void_p(addr), buf, size,
                                          ctypes.byref(got)):
            return None
        return buf.raw[:got.value]

    def read_u8(self, a):
        b = self.read(a, 1)
        return b[0] if b else None

    def read_i32(self, a):
        b = self.read(a, 4)
        return struct.unpack("<i", b)[0] if b and len(b) == 4 else None

    def read_u32(self, a):
        b = self.read(a, 4)
        return struct.unpack("<I", b)[0] if b and len(b) == 4 else None

    def read_u64(self, a):
        b = self.read(a, 8)
        return struct.unpack("<Q", b)[0] if b and len(b) == 8 else None

    def read_f32(self, a):
        b = self.read(a, 4)
        return struct.unpack("<f", b)[0] if b and len(b) == 4 else None

    def read_cstr(self, a, maxlen=96):
        if not a:
            return None
        b = self.read(a, maxlen)
        if not b:
            return None
        z = b.find(b"\0")
        if z > 0:
            b = b[:z]
        return b.decode("utf-8", "replace") if b else None

    def write(self, addr, data):
        n = ctypes.c_size_t(0)
        buf = ctypes.create_string_buffer(data, len(data))
        old = wintypes.DWORD(0)
        kernel32.VirtualProtectEx(self.h, ctypes.c_void_p(addr), len(data), 0x40, ctypes.byref(old))
        ok = kernel32.WriteProcessMemory(self.h, ctypes.c_void_p(addr), buf, len(data),
                                         ctypes.byref(n))
        kernel32.VirtualProtectEx(self.h, ctypes.c_void_p(addr), len(data), old.value,
                                  ctypes.byref(old))
        return bool(ok) and n.value == len(data)

    def write_i32(self, addr, value):
        return self.write(addr, struct.pack("<i", int(value)))

    def write_u32(self, addr, value):
        return self.write(addr, struct.pack("<I", int(value) & 0xFFFFFFFF))

    # ------------------------------------------------------------ 区域
    def regions(self, refresh=False):
        if self._regions is not None and not refresh:
            return self._regions
        out, addr = [], 0
        mbi = MEMORY_BASIC_INFORMATION64()
        while addr < 0x7FFFFFFF0000:
            if not kernel32.VirtualQueryEx(self.h, ctypes.c_void_p(addr), ctypes.byref(mbi),
                                           ctypes.sizeof(mbi)):
                break
            size = mbi.RegionSize or 0x1000
            if (mbi.State == MEM_COMMIT and mbi.Protect not in (PAGE_NOACCESS, PAGE_GUARD)
                    and (mbi.Protect & 0xFF) in READABLE):
                out.append(Region(mbi.BaseAddress, size, mbi.Protect, mbi.Type))
            addr = mbi.BaseAddress + size
        self._regions = out
        return out

    def snapshot(self, region_filter=None, progress=None):
        return Snapshot(self, region_filter, progress)

    @staticmethod
    def decode(raw, maxv):
        if raw is None:
            return None
        if 0 <= raw <= maxv:
            return raw
        v = raw ^ MAGIC
        return v if 0 <= v <= maxv else None

    @staticmethod
    def encode(value, magic):
        return (value ^ MAGIC) if magic else value


# ====================================================================== Snapshot
class Snapshot:
    """可读内存的一次性快照，之后的查找都在本地内存里做（memchr 速度）。"""

    def __init__(self, game: Game, region_filter=None, progress=None):
        self.game = game
        self.index = []          # [(vaddr, off, size)]
        chunks = []
        total = 0
        regs = [r for r in game.regions() if not region_filter or region_filter(r)]
        regs.sort(key=lambda r: r.base)
        for r in regs:
            data = game.read(r.base, r.size)
            if not data:
                continue
            self.index.append((r.base, total, len(data)))
            chunks.append(data)
            total += len(data)
            if progress and (len(self.index) % 300 == 0):
                progress(f"读取快照 {total / (1 << 20):.0f} MiB")
        self.buf = b"".join(chunks)
        chunks.clear()
        self.total = total
        if progress:
            progress(f"快照完成 {total / (1 << 20):.0f} MiB")

    # -------------------------------------------------------------- 地址映射
    def _to_vaddr(self, pos):
        lo, hi = 0, len(self.index) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            base, off, size = self.index[mid]
            if pos < off:
                hi = mid - 1
            elif pos >= off + size:
                lo = mid + 1
            else:
                return base + (pos - off)
        return None

    def read(self, addr, size):
        for base, off, sz in self.index:
            if base <= addr and addr + size <= base + sz:
                return self.buf[off + (addr - base): off + (addr - base) + size]
        return self.game.read(addr, size)

    def read_u8(self, a):
        b = self.read(a, 1)
        return b[0] if b else None

    def read_u32(self, a):
        b = self.read(a, 4)
        return struct.unpack("<I", b)[0] if b and len(b) == 4 else None

    def read_u64(self, a):
        b = self.read(a, 8)
        return struct.unpack("<Q", b)[0] if b and len(b) == 8 else None

    def read_cstr(self, a, maxlen=96):
        if not a:
            return None
        b = self.read(a, maxlen)
        if not b:
            return None
        z = b.find(b"\0")
        if z > 0:
            b = b[:z]
        return b.decode("utf-8", "replace") if b else None

    # -------------------------------------------------------------- 查找
    def find(self, pattern, limit=None):
        out = []
        i = self.buf.find(pattern)
        while i >= 0:
            a = self._to_vaddr(i)
            if a is not None:
                out.append(a)
            if limit and len(out) >= limit:
                break
            i = self.buf.find(pattern, i + 1)
        return out

    def find_u64(self, target, aligned=True, limit=None):
        pat = struct.pack("<Q", target)
        out = []
        i = self.buf.find(pat)
        while i >= 0:
            a = self._to_vaddr(i)
            if a is not None and (not aligned or a % 8 == 0):
                out.append(a)
                if limit and len(out) >= limit:
                    break
            i = self.buf.find(pat, i + 1)
        return out

    def find_u64_many(self, targets):
        """一次扫描：找出所有等于 targets 中任一值的 8 字节位置。

        返回 {value: [addr, ...]}。有 numpy 时用 searchsorted 向量化（1.5 GiB 约 1-3 秒）；
        没有 numpy 时退回逐目标 bytes.find（慢一些但结果一致）。
        """
        tset = sorted({int(t) for t in targets if t})
        out = {}
        if not tset or not self.buf:
            return out
        try:
            import numpy as np
        except ImportError:
            for t in tset:
                out[t] = self.find_u64(t)
            return out
        ts = np.array(tset, dtype=np.uint64)
        n = (len(self.buf) // 8) * 8
        arr = np.frombuffer(self.buf, dtype=np.uint64, count=n // 8)
        idx = np.searchsorted(ts, arr)
        valid = idx < ts.size
        hit = np.zeros(arr.shape, dtype=bool)
        if valid.any():
            hv = ts[idx[valid]] == arr[valid]
            sub = np.zeros(arr.shape, dtype=bool)
            sub[valid] = hv
            hit = sub
        for k in np.nonzero(hit)[0]:
            v = int(arr[k])
            a = self._to_vaddr(int(k) * 8)
            if a is not None:
                out.setdefault(v, []).append(a)
        return out

    def find_string_addrs(self, text):
        hits = self.find(text.encode() + b"\0")
        return [a for a in hits if not _is_ident(self.read_u8(a - 1))]

    # -------------------------------------------------------------- 类发现
    def discover_all_classes(self, namespace="RCGame", progress=None):
        """找出命名空间下全部类型：{类名: Il2CppClass*}。"""
        t0 = time.time()
        ns_addrs = self.find_string_addrs(namespace)
        if not ns_addrs:
            raise RuntimeError("找不到命名空间字符串，游戏可能还没初始化完成")
        if progress:
            progress(f"命名空间字符串 {len(ns_addrs)} 处 ({time.time()-t0:.1f}s)")
        ptrs = self.find_u64_many(ns_addrs)
        if progress:
            progress(f"批量指针搜索完成 ({time.time()-t0:.1f}s)")
        cls_set = set()
        for _v, plist in ptrs.items():
            for p_ in plist:
                cls_set.add(p_ - CLS_NS_OFF)
        if progress:
            progress(f"候选类型 {len(cls_set)} 个 ({time.time()-t0:.1f}s)")
        # 批量读取类名（连续读，减少调用开销）
        out = {}
        for cls in cls_set:
            nm = self.read_cstr(self.read_u64(cls + CLS_NAME_OFF))
            if nm:
                out.setdefault(nm, cls)
        if progress:
            progress(f"类名解析完成 {len(out)} 个 ({time.time()-t0:.1f}s)")
        return out

    def instances_of(self, cls, limit=None):
        return self.find_u64(cls, limit=limit)


# ====================================================================== 缓存
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "cache")

# 类型表完整性判据（2026-10-31 事故）：
# 修改器一看到 ReverseCollapse.exe 就立刻扫描内存，但那时 IL2CPP 元数据可能还没
# 加载完，只找到十几个类型就存进了缓存；缓存 key 是 pid:创建时间:模块基址，
# 同一局游戏内永远命中 → 之后一直找不到 RCMapBattleManager/ItemData，
# 表现为"未进入战斗"，且按钮全都不生效。
# 1.0.7.30 实测：完整扫描 1071~1128 个类型，残缺扫描只有 12 个。
MIN_CLASSES = 200
REQUIRED_CLASSES = ("RCMapBattleManager", "UnitBattle", "UnitData",
                    "ItemData", "RCGamePlayManager")


def classes_look_complete(classes) -> tuple[bool, str]:
    """判断类型表是否扫全了。返回 (是否完整, 原因)。"""
    if not classes:
        return False, "类型表为空"
    if len(classes) < MIN_CLASSES:
        return False, f"只扫到 {len(classes)} 个类型（正常 ≥{MIN_CLASSES}）"
    missing = [k for k in REQUIRED_CLASSES if k not in classes]
    if missing:
        return False, "缺少关键类型：" + ", ".join(missing)
    return True, f"{len(classes)} 个类型"


def load_class_cache(key):
    try:
        with open(os.path.join(CACHE_DIR, "classes.json"), encoding="utf-8") as f:
            d = json.load(f)
        if d.get("key") == key:
            out = {k: int(v, 16) if isinstance(v, str) else int(v)
                   for k, v in d.get("classes", {}).items()}
            ok, why = classes_look_complete(out)
            if ok:
                return out
            print(f"[engine] 忽略不完整的类型缓存（{why}），将重新扫描")
    except Exception:
        pass
    return None


def save_class_cache(key, classes):
    ok, why = classes_look_complete(classes)
    if not ok:
        # 关键：残缺的表**绝不落盘**，否则同一局游戏内会被反复复用
        print(f"[engine] 类型表不完整（{why}），不写入缓存")
        return False
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(os.path.join(CACHE_DIR, "classes.json"), "w", encoding="utf-8") as f:
        json.dump({"key": key,
                   "classes": {k: f"0x{v:X}" for k, v in classes.items()}},
                  f, ensure_ascii=False)
    return True
