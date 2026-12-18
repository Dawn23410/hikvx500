# -*- coding: utf-8 -*-
"""hikvx500 异常类型。"""


class VX500Error(Exception):
    """所有 hikvx500 异常的基类。"""


class VX500Timeout(VX500Error):
    """等待相机响应 / 图像超时。"""


class VX500ProtocolError(VX500Error):
    """协议帧不合法或相机返回错误状态。"""

    def __init__(self, message, status=None, command=None):
        super().__init__(message)
        self.status = status
        self.command = command


class VX500AuthError(VX500Error):
    """登录认证失败（用户名/密码错误）。"""


class VX500NotOpen(VX500Error):
    """相机尚未 open() 就调用需要连接的操作。"""


class VX500NodeError(VX500Error):
    """GenICam 节点不存在或类型不匹配。"""
