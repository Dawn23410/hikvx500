# -*- coding: utf-8 -*-
"""真机验证脚本：分阶段测试发现/登录/GenICam/参数/取图，逐项打印结果。"""
import os
import sys
import time

from hikvx500 import VX500Camera, discover
from hikvx500.errors import VX500Error

HOST = os.environ.get("HIKVX500_HOST")  # None = 自动发现

print("=== [1] discover ===", flush=True)
try:
    devs = discover(2.0)
    print("  found", len(devs), "device(s)")
    for d in devs:
        print("   ", d)
except Exception as e:
    print("  discover ERROR:", type(e).__name__, e, flush=True)

print("=== [2] open (login + genicam) ===", flush=True)
cam = VX500Camera(HOST, timeout=1.5, retries=3)
t0 = time.time()
try:
    cam.open()
    print("  open OK in %.2fs" % (time.time() - t0), flush=True)
    print("  genicam nodes:", len(cam.genicam) if cam.genicam else 0, flush=True)
except Exception as e:
    print("  open ERROR:", type(e).__name__, e, flush=True)

if cam.is_open:
    print("=== [3] read params ===", flush=True)
    for name in ("Width", "Height", "ExposureTime", "ExposureAuto", "GainAuto", "TriggerMode"):
        try:
            v = cam.get(name)
            print("  %s = %r" % (name, v), flush=True)
        except Exception as e:
            print("  %s ERROR: %s %s" % (name, type(e).__name__, e), flush=True)

    print("=== [4] grab frame ===", flush=True)
    try:
        frame = cam.grab(timeout=8.0)
        out = "live_shot.jpg"
        frame.save(out)
        print("  GRAB OK: %dx%d %d bytes -> %s" % (frame.width, frame.height, len(frame.jpeg), out), flush=True)
    except Exception as e:
        print("  grab ERROR:", type(e).__name__, e, flush=True)

cam.close()
print("=== DONE ===", flush=True)
