# -*- coding: utf-8 -*-
"""示例：列出并控制所有官方 app 可访问节点。"""
import os
from hikvx500 import VX500Camera

HOST = os.environ.get("HIKVX500_HOST")  # None = 自动发现

with VX500Camera(HOST) as cam:
    # 全部可访问特性
    feats = cam.features()
    print("Total features:", len(feats))
    for f in feats:
        print(" ", f)

    # 按类型筛选
    for nt in ("Enumeration", "Command"):
        sub = cam.features(nt)
        print("%s: %d" % (nt, len(sub)))
        for f in sub[:20]:
            print("   ", f.name)

    # 曝光 / 增益控制
    print("ExposureTime =", cam.get("ExposureTime"))
    cam.set("ExposureTime", 10000)
    cam.set_exposure_auto(False)
    print("after set:", cam.get("ExposureTime"))
