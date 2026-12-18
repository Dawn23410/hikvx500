# -*- coding: utf-8 -*-
"""GVCP 协议帧编解码与底层常量.

协议逆向结论（来自真机抓包分析）：

VX500 智能相机使用 **私有封装的 GigE Vision 控制协议（GVCP）**。
帧结构（大端）::

    请求:  42 01 | CMD(2) | LEN(2) | REQID(2) | PAYLOAD(LEN)
    响应:  00 00 | ACK(2) | LEN(2) | REQID(2) | PAYLOAD(LEN)

命令码（CMD -> ACK = CMD | 0x01）::

    0x80 READ_REG       -> 0x81   读寄存器: payload = addr(4)，返回 4 字节值
    0x82 WRITE_REG      -> 0x83   写寄存器: payload = addr(4) + value(4)
    0x84 WRITE_MEM      -> 0x85   写内存块（含取图触发）
    0x86 USER_CMD       -> 0x87   私有命令（登录 / 扩展寄存器块）
    0x02 DISCOVERY      -> 0x03   发现

登录命令（CMD=0x86）payload::

    00 00 0a 00 00 00 00 01 | username 补齐 16B | MD5(password) 的 ASCII hex 32B

    凭据由调用方提供，库内不内置任何默认口令。

关键私有寄存器::

    0x00000b00 = UDP 命令通道本地端口
    0x00000b10 = 主机 IP
    0x00050000 = 图像回传 TCP 目标端口
    0x00050004 = 图像回传目标 IP
"""

import struct
from dataclasses import dataclass, field
from typing import Optional

MAGIC = 0x4201

# 命令码
CMD_READ_REG = 0x80
CMD_WRITE_REG = 0x82
CMD_WRITE_MEM = 0x84
CMD_USER = 0x86
CMD_DISCOVERY = 0x02

CMD_NAMES = {
    0x80: "READ_REG", 0x81: "READ_REG_ACK",
    0x82: "WRITE_REG", 0x83: "WRITE_REG_ACK",
    0x84: "WRITE_MEM", 0x85: "WRITE_MEM_ACK",
    0x86: "USER_CMD", 0x87: "USER_CMD_ACK",
    0x02: "DISCOVERY", 0x03: "DISCOVERY_ACK",
}

# 私有寄存器地址
REG_CMD_PORT = 0x00000B00     # UDP 命令通道端口
REG_HOST_IP = 0x00000B10      # 主机 IP
REG_STREAM_PORT = 0x00050000  # 图像回传 TCP 端口
REG_STREAM_IP = 0x00050004    # 图像回传 IP

# GenICam XML 在相机中的起始地址与长度（从抓包分片推算）
GENICAM_XML_ADDR = 0x00100000
GENICAM_XML_SIZE = 0x1E200    # 约 123200 字节压缩数据


def ip_to_int(ip: str) -> int:
    """'192.168.1.100' -> 0xc0a80164。"""
    parts = [int(x) for x in ip.split(".")]
    if len(parts) != 4:
        raise ValueError("bad ip: %r" % ip)
    return (parts[0] << 24) | (parts[1] << 16) | (parts[2] << 8) | parts[3]


def int_to_ip(n: int) -> str:
    """0xc0a80164 -> '192.168.1.100'。"""
    return "%d.%d.%d.%d" % ((n >> 24) & 0xFF, (n >> 16) & 0xFF, (n >> 8) & 0xFF, n & 0xFF)


@dataclass
class GVCPCommand:
    """一个 GVCP 请求帧。"""
    command: int
    payload: bytes = b""
    reqid: int = 1
    magic: int = MAGIC

    def pack(self) -> bytes:
        return struct.pack(">HHHH", self.magic, self.command,
                           len(self.payload) & 0xFFFF, self.reqid & 0xFFFF) + self.payload

    @classmethod
    def read_reg(cls, addr: int, reqid: int = 1) -> "GVCPCommand":
        return cls(CMD_READ_REG, struct.pack(">I", addr), reqid)

    @classmethod
    def write_reg(cls, addr: int, value: int, reqid: int = 1) -> "GVCPCommand":
        return cls(CMD_WRITE_REG, struct.pack(">II", addr, value & 0xFFFFFFFF), reqid)

    @classmethod
    def login(cls, username: str, password_md5_hex: str, reqid: int = 2) -> "GVCPCommand":
        """构造登录命令。password_md5_hex 为 32 位小写 hex 字符串。"""
        user = username.encode("ascii")[:16].ljust(16, b"\x00")
        pwd = password_md5_hex.encode("ascii")[:32].ljust(32, b"\x00")
        payload = struct.pack(">II", 0x00000A00, 1) + user + pwd
        return cls(CMD_USER, payload, reqid)

    @classmethod
    def discovery(cls, reqid: int = 0xFFFF) -> "GVCPCommand":
        return cls(CMD_DISCOVERY, b"", reqid)

    def __repr__(self):
        name = CMD_NAMES.get(self.command, "0x%04x" % self.command)
        return "<GVCPCommand %s reqid=%d len=%d>" % (name, self.reqid, len(self.payload))


@dataclass
class GVCPAck:
    """一个 GVCP 响应帧。"""
    ack: int
    reqid: int
    payload: bytes
    raw: bytes = b""
    status: int = 0

    @classmethod
    def parse(cls, data: bytes) -> "GVCPAck":
        if len(data) < 8:
            raise ValueError("ack too short: %d" % len(data))
        head, ack, length, reqid = struct.unpack_from(">HHHH", data, 0)
        if head != 0x0000:
            # 某些响应首 2 字节是状态位，宽容处理
            pass
        payload = data[8:8 + length]
        return cls(ack=ack, reqid=reqid, payload=payload, raw=data[:8 + length], status=head)

    def value_u32(self) -> int:
        """READ_REG_ACK 的 4 字节寄存器值。"""
        if len(self.payload) < 4:
            raise ValueError("no u32 in ack payload")
        return struct.unpack_from(">I", self.payload, 0)[0]

    @property
    def name(self) -> str:
        return CMD_NAMES.get(self.ack, "0x%04x" % self.ack)

    def __repr__(self):
        return "<GVCPAck %s reqid=%d len=%d>" % (self.name, self.reqid, len(self.payload))


@dataclass
class DeviceInfo:
    """DISCOVERY_ACK 解析出的设备信息。"""
    ip: str = ""
    mac: str = ""
    model: str = ""
    vendor: str = ""
    serial: str = ""
    version: str = ""
    raw: bytes = field(default_factory=bytes, repr=False)

    def __str__(self):
        bits = []
        if self.model:
            bits.append(self.model)
        if self.ip:
            bits.append("@%s" % self.ip)
        if self.mac:
            bits.append("[%s]" % self.mac)
        if self.serial:
            bits.append("S/N %s" % self.serial)
        return " ".join(bits) or "<empty DeviceInfo>"


def parse_discovery_ack(data: bytes) -> Optional[DeviceInfo]:
    """解析标准 GVCP DISCOVERY_ACK（相机 -> 3966/3976）。

    抓包样本::

        00 00 00 03 00 f8 00 01 00 01 00 02 00 00 00 01
        00 00 34 bd 20 99 cb 83 00 00 00 07 00 00 00 05 ...
    """
    if len(data) < 16:
        return None
    _head, ack, length, reqid = struct.unpack_from(">HHHH", data, 0)
    if ack != 0x0003:
        return None
    body = data[8:8 + length]
    info = DeviceInfo(raw=data[:8 + length])
    # MAC 地址：标准 GVCP 在整体偏移 16；VX500 抓包中因有 2B 填充在偏移 18
    if len(data) >= 24:
        mac = data[16:22]
        if mac[0] == 0 and data[18] != 0:
            mac = data[18:24]
        info.mac = ":".join("%02x" % b for b in mac)
    # 扫描可打印 ASCII 串，提取型号 / 厂商 / 序列号 / 版本
    import re
    for m in re.finditer(rb"[\x20-\x7e]{4,}", body):
        s = m.group().decode("ascii", "ignore").strip()
        if not s:
            continue
        sup = s.upper()
        if not info.vendor and ("GEV" in sup or "HIK" in sup):
            info.vendor = s
        elif not info.model and any(k in sup for k in ("DT-", "MV-", "SC-", "CAMERA")):
            info.model = s
        elif not info.version and re.search(r"V\d+\.\d+", s):
            info.version = s
    # 尝试从 body 找 IP（4 字节，形如 192.168.x.x）
    for i in range(0, len(body) - 3):
        b = body[i:i + 4]
        if b[0] == 192 and b[1] == 168:
            info.ip = ".".join(str(x) for x in b)
            break
    return info
