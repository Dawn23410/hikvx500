# -*- coding: utf-8 -*-
"""全量扫描：逐个验证相机所有可写节点的"写入->原始寄存器变化->恢复"是否真生效。

判据用**原始寄存器字节**（不是 get() 的符号名/缩放值），避免枚举别名与
Converter 缩放造成的误判。寄存器被写变 = 硬件状态真的变了，假 ACK 做不到。

安全：排除 reboot/reset/format/delete/IP/网关等危险节点；Command 单独跳过。

用法：
  "C:/Program Files/Python310/python.exe" examples/scan_all_controls.py [limit]
输出：scan_output/all_controls_scan.tsv
"""
import os
import sys, os, re, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from hikvx500 import VX500Camera, discover

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "proof")
os.makedirs(OUT_DIR, exist_ok=True)
OUT = os.path.join(OUT_DIR, "all_controls_scan.tsv")

DANGER = re.compile(
    r"^(DeviceReboot|CommandDeviceReset|CommandFormatEnsure|CommandProjectLoad|"
    r"CommandProjectSave|CommandProjectSaveAs|GevCurrent|GevPersistent|"
    r"GevMACAddress|PayloadSize)$", re.I)
DANGER_ANY = re.compile(
    r"deleteall|delete(sample|label|image|id)|erase|clearcoord|"
    r"user.?set|firmware|upgrade|formatensure|projectload|projectsave|"
    r"devicereset|reboot|saveimagecleanall", re.I)


def should_skip(name, node_type):
    if DANGER.match(name) or DANGER_ANY.search(name):
        return "dangerous"
    if node_type == "Command":
        return "command"
    return ""


def enum_int(fi, v):
    """符号名 -> 整数值；已是整数则原样返回。"""
    if isinstance(v, str):
        return fi.enum_values.get(v)
    return v


def pick_test_value(fi, old):
    """生成与 old 不同、且尽量合法的测试值。old 为原始整数。"""
    nt = fi.node_type
    if nt == "Enumeration":
        alts = [(n, v) for n, v in fi.enum_values.items() if v != old]
        return alts[0][1] if alts else None
    if nt == "Boolean":
        return 0 if old else 1
    if nt == "Integer":
        lo, hi = fi.minimum, fi.maximum
        cands = []
        if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and hi > lo:
            cands = [lo, hi, (lo + hi) // 2]
        else:
            cands = [old + 1, old + 10, old - 1, old + 100, 0, 1]
        for v in cands:
            if int(v) != int(old):
                return int(v)
        return None
    if nt == "Float":
        # Float 走 converter 时写的是用户单位值，这里先交给上层用语义值
        return None
    return None


def raw(c, fi):
    if fi.address is None:
        return None
    return c.read_memory(fi.address, fi.length)


def raw_int(b):
    return int.from_bytes(b, "big") if b is not None else None


# ---- 连接 ----
c = None
for attempt in range(8):
    try:
        discover(1.0)
        x = VX500Camera(os.environ.get("HIKVX500_HOST"), timeout=1.5, retries=2)
        x.open()
        if x.genicam and len(x.genicam) > 100:
            c = x
            break
        x.close()
    except Exception as e:
        print("open retry %d: %s" % (attempt + 1, e), flush=True)
    time.sleep(1.0)
if not c:
    raise SystemExit("cannot open camera")

for n, v in (("ExposureAuto", "off"), ("GainMode", "off")):
    try:
        c.set(n, v)
    except Exception:
        pass

fs = c.features()
limit = int(sys.argv[1]) if len(sys.argv) > 1 else 0

# 表头（预处理已扫描结果，避免重复写文件混乱）
header = "name\ttype\taccess\taddr\tskip\tbefore\tbefore_raw\ttest\tafter_raw\trestored_raw\tverdict\tnote"
with open(OUT, "w", encoding="utf-8") as f:
    f.write(header + "\n")

rows = []
t0 = time.monotonic()
count = 0
for fi in fs:
    if limit and count >= limit:
        break
    name, nt = fi.name, fi.node_type
    skip = should_skip(name, nt)
    if skip:
        rows.append((name, nt, fi.access, fi.address or 0, skip,
                     "", "", "", "", "", "SKIP", ""))
        continue
    if fi.address is None:
        rows.append((name, nt, fi.access, 0, "", "", "", "", "", "", "SKIP",
                     "no register address"))
        continue
    count += 1
    before = before_raw = test = after_raw = restored_raw = ""
    verdict, note = "FAIL", ""
    try:
        old_sem = c.get(name)
        r0 = raw(c, fi)
        v0 = raw_int(r0)
        before = repr(old_sem)
        before_raw = r0.hex() if r0 else ""
        nv = None
        if nt == "Float":
            # Float：用语义值加一个步长，set 内部处理 converter
            try:
                f = float(old_sem)
                nv = f + (1.0 if abs(f) < 1e6 else f * 0.1)
            except Exception:
                nv = None
        else:
            nv = pick_test_value(fi, enum_int(fi, old_sem) if nt == "Enumeration" else v0)
        if nv is None:
            verdict = "SKIP"
            note = "no test value"
        else:
            test = repr(nv)
            c.set(name, nv)
            time.sleep(0.05)
            r1 = raw(c, fi)
            v1 = raw_int(r1)
            after_raw = r1.hex() if r1 else ""
            changed = (r1 != r0)
            # 恢复
            c.set(name, old_sem)
            time.sleep(0.03)
            r2 = raw(c, fi)
            restored_raw = r2.hex() if r2 else ""
            if changed:
                verdict = "PASS"
                if r2 != r0:
                    note = "restore differs (stateful)"
            else:
                verdict = "NOEFFECT"
                note = "raw unchanged"
    except Exception as e:
        verdict = "ERROR"
        note = "%s: %s" % (type(e).__name__, str(e)[:70])
    rows.append((name, nt, fi.access, fi.address or 0, "", before, before_raw,
                 test, after_raw, restored_raw, verdict, note))

    if count % 40 == 0:
        with open(OUT, "a", encoding="utf-8") as f:
            for r in rows:
                f.write("\t".join(str(x).replace("\t", " ") for x in r) + "\n")
        rows = []
        print("scanned %d/%d (%.1fs)" % (count, len(fs), time.monotonic() - t0),
              flush=True)

with open(OUT, "a", encoding="utf-8") as f:
    for r in rows:
        f.write("\t".join(str(x).replace("\t", " ") for x in r) + "\n")

summary = {}
bytype = {}
for line in open(OUT, encoding="utf-8").read().splitlines()[1:]:
    p = line.split("\t")
    if len(p) < 11:
        continue
    v = p[10]
    summary[v] = summary.get(v, 0) + 1
    if v == "PASS":
        bytype[p[1]] = bytype.get(p[1], 0) + 1

print("\n===== 汇总 =====")
for k in sorted(summary):
    print("  %-10s %d" % (k, summary[k]))
print("PASS by type:", bytype)
print("elapsed %.1fs" % (time.monotonic() - t0))
print("result:", OUT)
c.close()
