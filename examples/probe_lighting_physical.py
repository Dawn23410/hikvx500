# -*- coding: utf-8 -*-
"""深挖：频闪光源为什么取图无像素变化？检查全部相关节点当前值并尝试频闪时序。"""
import os
import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from hikvx500 import VX500Camera, discover
from PIL import Image, ImageStat, ImageChops
import io

def load(j): return Image.open(io.BytesIO(j)).convert("L")
def mean(j): return ImageStat.Stat(load(j)).mean[0]
def diff(a, b):
    d = ImageChops.difference(load(a), load(b)).point(lambda v: 255 if v > 3 else 0)
    return 100.0 * d.histogram()[255] / (load(a).size[0] * load(a).size[1])

c = None
for _ in range(6):
    try:
        discover(1.0)
        x = VX500Camera(os.environ.get("HIKVX500_HOST"), timeout=1.5, retries=2); x.open()
        if x.genicam and len(x.genicam) > 100: c = x; break
        x.close()
    except Exception: pass
    time.sleep(0.8)
if not c: raise SystemExit("open failed")

print("===== 所有含 Light/Flash 的节点的当前值 =====")
for f in c.features():
    if "light" in f.name.lower() or "flash" in f.name.lower() or "strobe" in f.name.lower():
        try:
            v = c.get(f.name)
        except Exception as e:
            v = "ERR:%s" % type(e).__name__
        print("  %-38s %-14s addr=0x%08x len=%d RW=%s  value=%s"
              % (f.name, f.node_type, f.address or 0, f.length, f.access, v))

print("\n===== 固定曝光 8000us，测频闪配置 =====")
c.set("ExposureAuto", "off"); c.set("ExposureTime", 8000); time.sleep(0.3)

def shot(tag):
    f = c.grab(timeout=8.0)
    return f.jpeg

# 基线
c.set("AimingLight", "off")
c.set("LightingEnable", False)
time.sleep(0.3); base = shot("lp_base")
print("baseline mean=%.2f" % mean(base))

# 尝试各种频闪配置
configs = [
    ("enable only", [("LightingEnable", True)]),
    ("enable+duration", [("LightingEnable", True), ("LightingDuration", 8000)]),
    ("flash_long", [("FlashMode", "flash_long"), ("LightingEnable", True), ("LightingDuration", 8000)]),
    ("flash_strobe", [("FlashMode", "flash_strobe"), ("LightingEnable", True), ("LightingDuration", 8000)]),
    ("flash_long_600w", [("FlashMode", "flash_long_600w"), ("LightingEnable", True), ("LightingDuration", 8000)]),
    ("aim on + flash", [("AimingLight", "on"), ("LightingEnable", True), ("LightingDuration", 8000)]),
]
for name, ops in configs:
    try:
        # 复位
        c.set("LightingEnable", False); c.set("AimingLight", "off")
        c.set("FlashMode", "flash_strobe"); c.set("LightingDuration", 100)
        time.sleep(0.2)
        for k, v in ops: c.set(k, v)
        time.sleep(0.5)
        j = shot("lp_" + name.replace(" ", "_").replace("+", "_"))
        print("  %-18s mean=%7.2f diff=%.2f%%  (FlashMode=%s Dur=%s En=%s)"
              % (name, mean(j), diff(base, j), c.get("FlashMode"),
                 c.get("LightingDuration"), c.get("LightingEnable")))
    except Exception as e:
        print("  %-18s ERROR %s: %s" % (name, type(e).__name__, e))

# 通道对比（flash_long 模式）
print("\n===== 通道对比（flash_long + 8000us）=====")
try:
    c.set("LightingEnable", False); c.set("AimingLight", "off")
    c.set("FlashMode", "flash_long"); c.set("LightingDuration", 8000)
    c.set("LightingEnable", True); time.sleep(0.3)
    for ch in ("up", "down", "left", "right", "mid", "all"):
        c.set("LightingSelect", ch); time.sleep(0.4)
        j = shot("lp_ch_" + ch)
        print("  ch=%-6s mean=%7.2f diff_from_base=%.2f%% readback=%s"
              % (ch, mean(j), diff(base, j), c.get("LightingSelect")))
except Exception as e:
    print("ERROR", e)

c.close()
