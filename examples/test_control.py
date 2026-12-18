# -*- coding: utf-8 -*-
"""验证完整控制 API：列节点、读写参数、枚举、Command。"""
import os
import sys
from hikvx500 import VX500Camera

with VX500Camera(os.environ.get("HIKVX500_HOST"), timeout=1.5) as cam:
    print("genicam nodes:", len(cam.genicam))
    feats = cam.features()
    print("accessible features:", len(feats))
    from collections import Counter
    print("by type:", dict(Counter(f.node_type for f in feats)))

    print("\n--- key params (read) ---")
    for n in ("Width", "Height", "ExposureTime", "ExposureAuto", "GainAuto",
              "TriggerMode", "AcquisitionMode", "PixelFormat", "FrameRate", "Brightness"):
        try:
            print("  %-18s = %r" % (n, cam.get(n)))
        except Exception as e:
            print("  %-18s ERR %s" % (n, type(e).__name__))

    print("\n--- enums ---")
    for n in ("ExposureAuto", "TriggerMode", "AcquisitionMode"):
        try:
            fi = cam.feature_info(n)
            print("  %s: %s" % (n, fi.enum_values))
        except Exception as e:
            print("  %s ERR %s" % (n, e))

    print("\n--- write exposure & readback ---")
    try:
        old = cam.get("ExposureTime")
        print("  old =", old)
        cam.set("ExposureTime", 15000)
        new = cam.get("ExposureTime")
        print("  new =", new)
        cam.set("ExposureTime", old)   # 恢复
        print("  restored =", cam.get("ExposureTime"))
    except Exception as e:
        print("  set ERR", type(e).__name__, e)

    print("\n--- Enum set by name ---")
    try:
        old = cam.get("ExposureAuto")
        cam.set("ExposureAuto", "off")
        print("  ExposureAuto -> off, now =", cam.get("ExposureAuto"))
        cam.set("ExposureAuto", old if isinstance(old, int) else 0)
    except Exception as e:
        print("  enum set ERR", type(e).__name__, e)

print("DONE")
