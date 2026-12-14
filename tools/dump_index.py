"""解析 dump.cs，建立 (类, 方法) -> RVA 索引。

注意：Il2CppDumper 的 dump.cs 里 **`// RVA:` 注释在方法签名之前**，
所以必须"记住上一行 RVA，再配上紧邻的签名行"，不能反过来。

用法：
    python tools/dump_index.py --class RCGamePlayManager            # 列该类所有方法+RVA
    python tools/dump_index.py --class RCGamePlayManager --grep Item
    python tools/dump_index.py --method set_itemNum                # 全库按方法名查
"""
from __future__ import annotations

import re
import sys

DUMP = r"D:\Temp\rc-dump2\dump.cs"

RE_NS = re.compile(r"^// Namespace:\s*(\S+)")
RE_CLS = re.compile(r"^(?:public|internal|private|protected)?\s*(?:sealed\s+|abstract\s+|static\s+|partial\s+)*"
                    r"(?:class|struct|interface|enum)\s+([A-Za-z_<>.`0-9]+)")
RE_RVA = re.compile(r"^\s*//\s*RVA:\s*(0x[0-9A-Fa-f]+)\s+Offset:\s*(0x[0-9A-Fa-f]+)")
RE_SIG = re.compile(r"^\s*(?:public|private|protected|internal|virtual|override|static|sealed|abstract|extern|unsafe|new|readonly|\s)+")


def parse(path=DUMP):
    """返回 (rows, fields)；row = (ns, cls, rva, sig)"""
    rows = []
    fields = {}   # (ns, cls) -> [(name, offset)]
    ns = ""
    cls = None
    pending_rva = None
    depth = 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = RE_NS.match(line)
            if m:
                ns = m.group(1)
                continue
            m = RE_RVA.match(line)
            if m:
                pending_rva = int(m.group(1), 16)
                continue
            if line.startswith("public class ") or line.startswith("public struct ") \
                    or line.startswith("internal class ") or line.startswith("public sealed class ") \
                    or line.startswith("public abstract class ") or line.startswith("public static class "):
                m = RE_CLS.match(line)
                if m and "// TypeDefIndex" in line:
                    cls = m.group(1)
                    continue
            # 字段行: public int xxx; // 0x10
            if cls and "// 0x" in line and line.strip().endswith(";") is False:
                fm = re.search(r"^\s*(?:public|private|protected|internal|static|readonly|volatile|\s)+"
                               r"[\w<>\[\],\.\? ]+\s+([A-Za-z_][\w]*)\s*;\s*//\s*(0x[0-9A-Fa-f]+)\s*$", line)
                if fm:
                    fields.setdefault((ns, cls), []).append((fm.group(1), int(fm.group(2), 16)))
                    continue
            if pending_rva is not None:
                s = line.strip()
                # 方法签名形如 `public void set_itemNum(int value) { }`
                if s and not s.startswith("//") and "(" in s and s.rstrip().endswith("}"):
                    rows.append((ns, cls, pending_rva, s))
                    pending_rva = None
    return rows, fields


def main(argv):
    rows, fields = parse()
    if not argv:
        print(f"methods={len(rows)} classes={len(fields)}")
        return
    if "--method" in argv:
        kw = argv[argv.index("--method") + 1]
        for ns, cls, rva, sig in rows:
            if kw in sig:
                print(f"0x{rva:08X}  {ns}.{cls} :: {sig}")
        return
    cls_kw = argv[argv.index("--class") + 1] if "--class" in argv else None
    grep = argv[argv.index("--grep") + 1] if "--grep" in argv else None
    for (ns, c), fl in fields.items():
        if cls_kw and c != cls_kw:
            continue
        print(f"=== FIELDS {ns}.{c} ===")
        for n, o in fl:
            print(f"   +0x{o:02X}  {n}")
    for ns, c, rva, sig in rows:
        if cls_kw and c != cls_kw:
            continue
        if grep and grep.lower() not in sig.lower():
            continue
        print(f"0x{rva:08X}  {c} :: {sig}")


if __name__ == "__main__":
    main(sys.argv[1:])
