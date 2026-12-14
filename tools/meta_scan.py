"""从 global-metadata.dat 直接读出「类型 -> 字段名 -> 声明类型」清单（不需要 Il2CppDumper）。

IL2CPP 元数据里**没有**字段偏移（偏移是 il2cpp 运行时分配的），
所以这里给出的是"该找哪个字段"，真实偏移联机从 Il2CppClass->fields 读（live_probe.py）。

各段位置已按 1.0.7.30（metadata v24.4）实测确认：
  strings  @0xAC65C   len=1769240
  fields   @0x6B7A94  n=60519   (12 字节: nameIndex, typeIndex, token)
  types    @0x8166CC  n=11824   (stride 0x5C)

用法：
    python tools/meta_scan.py --classes Gene Talent        # 按关键字列类名
    python tools/meta_scan.py --fields GenePoint TalentKey # 按关键字列字段（含所属类）
    python tools/meta_scan.py CharacterData ItemData       # 打印这些类的字段明细
"""
from __future__ import annotations

import struct
import sys

META = (r"D:\steam\steamapps\common\Reverse Collapse Code Name Bakery\windows"
        r"\ReverseCollapse_Data\il2cpp_data\Metadata\global-metadata.dat")

STR_OFF, STR_SIZE = 0xAC65C, 1769240
FLD_OFF, FLD_N = 0x6B7A94, 60519
TYP_OFF, TYP_N, STRIDE = 0x8166CC, 11824, 0x5C

# fieldStart / field_count 在 Il2CppTypeDefinition 里的位置（已实测：ItemData/UnitData 对得上）
IDX_FIELDSTART = 9
US_FIELDCOUNT = 2

# 常用 Il2CppTypeEnum（运行时从 Il2CppType 的 bits 里读，这里只做参考）
TYPE_ENUM = {
    0x01: "void", 0x02: "bool", 0x03: "char", 0x04: "sbyte", 0x05: "byte",
    0x06: "short", 0x07: "ushort", 0x08: "int", 0x09: "uint", 0x0A: "long",
    0x0B: "ulong", 0x0C: "float", 0x0D: "double", 0x0E: "string",
    0x0F: "ptr", 0x11: "valuetype", 0x12: "class", 0x14: "array",
    0x15: "genericinst", 0x18: "intptr", 0x19: "uintptr", 0x1C: "object",
}


class Meta:
    def __init__(self, path=META):
        self.d = open(path, "rb").read()
        sanity, version = struct.unpack_from("<Ii", self.d, 0)
        assert sanity == 0xFAB11BAF, hex(sanity)
        self.version = version
        self.types = []
        for k in range(TYP_N):
            b = TYP_OFF + k * STRIDE
            vals = struct.unpack_from("<17i", self.d, b)
            us = struct.unpack_from("<8H", self.d, b + 68)
            self.types.append({
                "name": self.s(vals[0]), "ns": self.s(vals[1]),
                "field_start": vals[IDX_FIELDSTART], "field_count": us[US_FIELDCOUNT],
                "method_count": us[0], "token": struct.unpack_from("<I", self.d, b + 88)[0],
            })
        self.by_name = {}
        for t in self.types:
            self.by_name.setdefault(t["name"], []).append(t)

    def s(self, idx):
        if not (0 <= idx < STR_SIZE):
            return None
        st = STR_OFF + idx
        e = self.d.find(b"\0", st)
        return self.d[st:e].decode("utf-8", "replace") if e > 0 else None

    def field(self, k):
        if not (0 <= k < FLD_N):
            return None
        ni, ti, _tok = struct.unpack_from("<iiI", self.d, FLD_OFF + k * 12)
        return self.s(ni), ti

    def fields(self, t):
        out = []
        for k in range(t["field_start"], t["field_start"] + t["field_count"]):
            f = self.field(k)
            if f:
                out.append((f[0], f[1]))
        return out

    # ---------------------------------------------------------------- 查询
    def classes_matching(self, kw, ns=None):
        kw = kw.lower()
        out = []
        for t in self.types:
            if ns and t["ns"] != ns:
                continue
            if kw in (t["name"] or "").lower():
                out.append(t)
        return out

    def fields_matching(self, kw):
        """[(class_name, ns, field_name, type_idx)]"""
        kw = kw.lower()
        out = []
        for t in self.types:
            for nm, ti in self.fields(t):
                if nm and kw in nm.lower():
                    out.append((t["name"], t["ns"], nm, ti))
        return out


def main(argv):
    m = Meta()
    if not argv:
        print(f"types={len(m.types)} 用法: --classes KW | --fields KW | 类名...")
        return
    if argv[0] == "--classes":
        for kw in argv[1:]:
            print(f"=== classes matching {kw} ===")
            for t in m.classes_matching(kw):
                print(f"  {t['ns']}.{t['name']}  fields={t['field_count']} methods={t['method_count']}")
        return
    if argv[0] == "--fields":
        for kw in argv[1:]:
            print(f"=== fields matching {kw} ===")
            for cn, ns, fn, ti in m.fields_matching(kw):
                print(f"  {ns}.{cn}.{fn}   (typeIdx={ti})")
        return
    if argv[0] == "--ns":
        want = argv[1]
        for t in m.types:
            if t["ns"] == want:
                print(f"{t['name']:45s} fields={t['field_count']:3d} methods={t['method_count']}")
        return
    for want in argv:
        hits = m.by_name.get(want, [])
        if not hits:
            print(f"!! 找不到类 {want}")
            continue
        for t in hits[:3]:
            print(f"=== {t['ns']}.{t['name']}  ({t['field_count']} fields) ===")
            for i, (fn, ti) in enumerate(m.fields(t)):
                print(f"   [{i:2d}] {fn:34s} typeIdx={ti}")


if __name__ == "__main__":
    main(sys.argv[1:])
