"""扫描存档 .bytes 文件，找“潜能密钥/潜能点”类字段的候选值。

存档是固定大小块（256KB/512KB/1MB），头部有一层简单混淆。
这里不强行反混淆，而是**按已知语义特征**做定位辅助：
  1. 打印头部字节，判断是否是单字节 XOR；
  2. 用启发式尝试若干 XOR key，看能否解出可读的 JSON/JSON-ish 文本；
  3. 若能解出 JSON，直接找 talentPoint / ownedGP / costGP。

用法: python tools/save_scan.py [存档目录]
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys

def _default_save_dir() -> str:
    """自动探测当前用户的 Reverse Collapse 存档目录。"""
    base = os.path.join(
        os.environ.get("USERPROFILE", ""),
        "AppData", "LocalLow", "SunBorn", "ReverseCollapse",
    )
    hits = sorted(glob.glob(os.path.join(base, "*", "UserData")), key=os.path.getmtime)
    return hits[-1] if hits else ""


def try_xor_plaintext(data: bytes, key: int) -> str | None:
    """单字节 XOR 后，看是否是 JSON 开头。"""
    head = bytes(b ^ key for b in data[:256])
    if head.lstrip()[:1] in (b"{", b"["):
        return head.decode("utf-8", "replace")
    return None


def scan_xor_keys(data: bytes, want=b"{"):
    """暴力找单字节 XOR key，使前 4KB 里出现 JSON 起始且可打印比例高。"""
    hits = []
    for k in range(256):
        head = bytes(b ^ k for b in data[:4096])
        printable = sum(1 for b in head if 9 <= b <= 13 or 32 <= b < 127) / len(head)
        if printable > 0.92 and head.lstrip()[:1] == want:
            hits.append(k)
    return hits


def main(argv):
    d = argv[0] if argv else _default_save_dir()
    if not d or not os.path.isdir(d):
        print("找不到存档目录，请作为参数传入：python tools/save_scan.py <UserData目录>")
        return
    files = sorted(glob.glob(os.path.join(d, "*.bytes")), key=os.path.getmtime)
    print(f"目录: {d}\n文件数: {len(files)}")
    for f in files[-6:]:
        raw = open(f, "rb").read()
        print(f"\n=== {os.path.basename(f)}  {len(raw)} B  head={raw[:8].hex()}")
        keys = scan_xor_keys(raw)
        if keys:
            print(f"  单字节 XOR 候选 key: {keys[:6]}")
            k = keys[0]
            txt = bytes(b ^ k for b in raw).decode("utf-8", "replace")
            for kw in ("talentPoint", "ownedGP", "costGP", "inheritData"):
                m = re.search(rf'"{kw}"\s*:\s*(-?\d+)', txt)
                if m:
                    print(f"  ★ {kw} = {m.group(1)}")
            z = txt.find("\0")
            print("  解出前 160 字符:", txt[:160].replace("\n", " "))
        else:
            print("  未找到单字节 XOR 明文（可能多层混淆/压缩）")


if __name__ == "__main__":
    main(sys.argv[1:])
