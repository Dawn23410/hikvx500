# -*- coding: utf-8 -*-
"""hikvx500 — 海康 VX500 智能相机纯 Python 控制库.

完全逆向自 GVCP/GenICam 协议抓包，不依赖任何厂商 SDK / DLL / OpenCV。
可在 Windows / Linux / macOS 上运行，只要能连到相机。

典型用法::

    from hikvx500 import VX500Camera, discover

    for dev in discover():
        print(dev)

    cam = VX500Camera()               # 自动发现；或传入相机 IP
    cam.open()                         # 密码从 HIKVX500_PASSWORD 环境变量读取
    print(cam.info)
    print("ExposureTime =", cam.get("ExposureTime"))
    cam.set("ExposureTime", 10000)
    frame = cam.grab()          # JPEG bytes
    with open("shot.jpg", "wb") as f:
        f.write(frame.jpeg)
    cam.close()
"""

from .errors import (
    VX500Error,
    VX500Timeout,
    VX500ProtocolError,
    VX500AuthError,
    VX500NotOpen,
    VX500NodeError,
)
from .protocol import DeviceInfo, GVCPCommand, GVCPAck
from .discovery import discover, discover_one
from .genicam import GenICamNode, FeatureInfo
from .camera import VX500Camera, Frame

__version__ = "1.0.0"
__all__ = [
    "VX500Camera",
    "Frame",
    "discover",
    "discover_one",
    "DeviceInfo",
    "GVCPCommand",
    "GVCPAck",
    "GenICamNode",
    "FeatureInfo",
    "VX500Error",
    "VX500Timeout",
    "VX500ProtocolError",
    "VX500AuthError",
    "VX500NotOpen",
    "VX500NodeError",
    "__version__",
]
