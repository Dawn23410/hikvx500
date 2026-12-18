# -*- coding: utf-8 -*-
"""最小示例：发现、登录、列参数、取图。"""
import os
from hikvx500 import VX500Camera, discover

HOST = os.environ.get("HIKVX500_HOST")  # None = 自动发现

if __name__ == "__main__":
    print("=== discover ===")
    for d in discover(2.0):
        print(" ", d)

    cam = VX500Camera(HOST)
    with cam:
        print("=== camera ===", cam)
        print("GenICam nodes:", len(cam.genicam) if cam.genicam else 0)
        print("Width x Height:", cam.width, "x", cam.height)
        try:
            print("ExposureTime:", cam.get("ExposureTime"))
        except Exception as e:
            print("ExposureTime read failed:", e)

        print("=== grab ===")
        frame = cam.grab()
        out = "example_shot.jpg"
        frame.save(out)
        print("Saved", out, frame.width, "x", frame.height, len(frame.jpeg), "bytes")
