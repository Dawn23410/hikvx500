# -*- coding: utf-8 -*-
"""VX500Camera — 主相机类.

实现完整取图与所有官方 app 可控制能力：
  - 发现 / 连接 / 登录（用户名 + MD5 密码，凭据由调用方提供）
  - 下载并解析 GenICam XML（1.6MB，全部控制节点）
  - 参数读写：get/set/invoke（曝光/增益/白平衡/触发/ROI/帧率/IO...）
  - 取图：配置图像回传端口 -> TCP 触发 -> 相机连回收 JPEG
  - 直接寄存器读写（高级用法）

凭据不随库分发。请通过构造参数或环境变量提供：

    export HIKVX500_PASSWORD='<your-password>'
    export HIKVX500_USER='<your-username>'    # 可选，默认 Admin

典型用法::

    cam = VX500Camera("<camera-ip>")           # 密码自动从环境变量读取
    cam.open()
    print(cam.info, cam.width, cam.height)
    cam.set("ExposureTime", 10000)
    frame = cam.grab()
    frame.save("shot.jpg")
    cam.close()
"""

import os
import socket
import struct
import hashlib
import threading
import time
from dataclasses import dataclass, field
from typing import Optional, Dict, Any, List, Callable

from .errors import (
    VX500Error, VX500Timeout, VX500ProtocolError, VX500AuthError,
    VX500NotOpen, VX500NodeError,
)
from .protocol import (
    GVCPCommand, GVCPAck, DeviceInfo, ip_to_int, int_to_ip,
    CMD_READ_REG, CMD_WRITE_REG, CMD_WRITE_MEM, CMD_USER,
    REG_CMD_PORT, REG_HOST_IP, REG_STREAM_PORT, REG_STREAM_IP,
    GENICAM_XML_ADDR, GENICAM_XML_SIZE,
)
from .transport import GVCPSession, TCPChannel, discover
from .genicam import GenICamNode, FeatureInfo

DEFAULT_USER = "Admin"             # GigE Vision 设备通用默认用户名（非凭据）
ENV_USER = "HIKVX500_USER"
ENV_PASSWORD = "HIKVX500_PASSWORD"
DEFAULT_CONTROL_PORT = 3966
TRIGGER_PORT = 9003
# TCP 触发帧（协议逆向，0x4f87 为固定校验值）
TRIGGER_FRAME = bytes.fromhex("4201008400000008000000020320000000004f87")
# 图像帧头魔数 "$gMp"
STREAM_MAGIC = b"\x24\x67\x4d\x70"
JPEG_SOI = b"\xff\xd8\xff"


@dataclass
class Frame:
    """一帧图像。"""
    jpeg: bytes
    width: int = 0
    height: int = 0
    timestamp: float = field(default_factory=time.time)
    index: int = 0
    header: bytes = b""

    def __len__(self):
        return len(self.jpeg)

    def save(self, path: str) -> str:
        with open(path, "wb") as f:
            f.write(self.jpeg)
        return path

    @property
    def array(self):
        """转 numpy 数组（需安装 numpy）。返回 None 表示无 numpy。"""
        try:
            import numpy as np
        except ImportError:
            return None
        try:
            import cv2
            return cv2.imdecode(np.frombuffer(self.jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
        except ImportError:
            return None


class VX500Camera:
    """海康 VX500 智能相机主类。

    参数:
        host: 相机 IP。None 时自动发现第一台。
        port: GVCP 命令端口（默认 3966）。
        user: 登录用户名。None 时从环境变量 HIKVX500_USER 读取，再回退到 'Admin'。
        password: 登录密码。None 时从环境变量 HIKVX500_PASSWORD 读取；
                  两者都没有则在 login() 时抛 VX500AuthError。
                  凭据绝不随库内置，必须由调用方提供。
        timeout: 单次请求超时秒数。
        retries: 请求重试次数。
    """

    def __init__(self, host: Optional[str] = None, port: int = DEFAULT_CONTROL_PORT,
                 user: Optional[str] = None, password: Optional[str] = None,
                 timeout: float = 1.0, retries: int = 3):
        self.host = host
        self.port = port
        self.user = user if user is not None else os.environ.get(ENV_USER, DEFAULT_USER)
        self.password = password if password is not None else os.environ.get(ENV_PASSWORD)
        self.timeout = timeout
        self.retries = retries
        self.session = GVCPSession(host or "", port, timeout, retries)
        self.genicam: Optional[GenICamNode] = None
        self.info = DeviceInfo(ip=host or "")
        self._opened = False
        self._stream_server: Optional[socket.socket] = None
        self._stream_port = 0
        self._stream_thread: Optional[threading.Thread] = None
        self._last_frame: Optional[Frame] = None
        self._frame_count = 0
        self._stop = threading.Event()

    # ---------- 生命周期 ----------
    def open(self) -> "VX500Camera":
        """连接相机：发现（如需）→ 登录 → 读取 GenICam。

        GenICam 下载对时序敏感（相机需在登录后准备好 XML），因此带重试。
        """
        if self._opened:
            return self
        if not self.host:
            dev = discover(timeout=2.0)
            if not dev:
                raise VX500Timeout("no camera discovered")
            self.host = dev[0].ip
            self.info = dev[0]
        self.session.host = self.host
        self.session.open()
        # 登录（必需）
        self.login(self.user, self.password)
        # 读取 GenICam XML：重试（首次常因相机未就绪而失败）
        # 若多次失败，做一次发现握手（相机在发现后会刷新会话，实测必要）
        def _try_read():
            try:
                gc = self._read_genicam()
                if gc is not None and len(gc) > 100:
                    return gc
            except Exception:
                pass
            return None

        for attempt in range(4):
            self.genicam = _try_read()
            if self.genicam is not None:
                break
            if attempt == 2:
                # 发现握手可唤醒相机的 XML 下发会话
                try:
                    discover(timeout=1.0)
                except Exception:
                    pass
            time.sleep(0.5)
            try:
                self.login(self.user, self.password)
            except VX500Error:
                pass
        self._opened = True
        return self

    def close(self):
        self._stop.set()
        self._close_stream_server()
        self.session.close()
        self._opened = False

    def __enter__(self):
        return self.open()

    def __exit__(self, *args):
        self.close()

    def _require_open(self):
        if not self._opened:
            raise VX500NotOpen("call open() first")

    @property
    def is_open(self) -> bool:
        return self._opened

    # ---------- 登录 ----------
    def login(self, user: Optional[str] = None, password: Optional[str] = None) -> bool:
        """登录认证。密码以 MD5 hex 发送（协议逆向确认）。

        凭据缺省时分别从 self.user / self.password、环境变量读取；
        仍无密码则抛 VX500AuthError，绝不使用内置默认口令。
        """
        user = user if user is not None else self.user
        password = password if password is not None else self.password
        if not password:
            raise VX500AuthError(
                "no password: pass password=... to VX500Camera, or set %s" % ENV_PASSWORD)
        md5 = hashlib.md5(password.encode("utf-8")).hexdigest()
        cmd = GVCPCommand.login(user, md5, self.session.next_reqid())
        ack = self.session.request(cmd, expect_ack=0x87, timeout=self.timeout)
        # 登录成功 ACK: 00 00 00 87 00 04 00 02 00 00 00 34
        if ack.ack != 0x87:
            raise VX500AuthError("login failed, ack=0x%04x" % ack.ack)
        self.user = user
        self.password = password
        # 配置主机 IP / 命令端口（抓包中登录后的固定步骤）
        local_ip = self.session.local_ip
        local_port = self.session.local_port
        try:
            self.session.write_reg(REG_HOST_IP, ip_to_int(local_ip))
            self.session.write_reg(REG_CMD_PORT, local_port)
        except VX500Error:
            pass
        return True

    # ---------- GenICam ----------
    def _read_genicam(self) -> Optional[GenICamNode]:
        """通过 CMD 0x84 分片读取相机内 GenICam XML zip 并解析。"""
        chunks: Dict[int, bytes] = {}
        # 抓包显示：先写 0x00000200=2 触发 XML 下发，再从 0x100000 连续读 1460B/片
        try:
            self.session.raw_request(
                GVCPCommand(CMD_WRITE_MEM, struct.pack(">II", 0x00000200, 2),
                            self.session.next_reqid()), expect_ack=0x85, timeout=self.timeout)
            time.sleep(0.15)   # 等待相机准备 XML 分片
        except VX500Error:
            pass
        addr = GENICAM_XML_ADDR
        max_addr = GENICAM_XML_ADDR + GENICAM_XML_SIZE
        while addr < max_addr:
            # 抓包确认：读 XML 分片用 CMD 0x84（payload=addr+len），ACK 0x85
            # 响应 payload = 地址回显(4B) + 数据(1460B)
            cmd = GVCPCommand(CMD_WRITE_MEM, struct.pack(">II", addr, 1460),
                              self.session.next_reqid())
            try:
                ack = self.session.request(cmd, expect_ack=0x85, timeout=self.timeout)
            except VX500Timeout:
                break
            if len(ack.payload) < 4:
                break
            data = ack.payload[4:]   # 跳过 4 字节地址回显
            chunks[addr] = data
            addr += len(data)
            if len(data) < 1460:
                break
        if not chunks:
            return None
        blob = b"".join(chunks[a] for a in sorted(chunks))
        try:
            return GenICamNode.from_zip_deflate(blob)
        except Exception:
            return None

    def features(self, node_type: Optional[str] = None) -> List[FeatureInfo]:
        """列出所有可访问特性（官方 app 能控的都在这）。"""
        self._require_open()
        if self.genicam is None:
            return []
        return self.genicam.list_features(node_type)

    def feature_info(self, name: str) -> FeatureInfo:
        self._require_open()
        if self.genicam is None:
            raise VX500NodeError("GenICam XML not loaded")
        return self.genicam.feature_info(name)

    def get(self, name: str) -> Any:
        """读一个 GenICam 特性值（Integer/Float/Enum/Boolean 自动转换）。"""
        self._require_open()
        if self.genicam is None:
            raise VX500NodeError("GenICam XML not loaded")
        fi = self.genicam.feature_info(name)
        nt = fi.node_type
        # 常量 Integer 节点
        if fi.address is None and fi.minimum is not None:
            return fi.minimum
        if fi.address is None:
            raise VX500NodeError("node has no register address: %s" % name)
        endian = ">" if fi.endian == "BigEndian" else "<"
        raw = self.read_memory(fi.address, fi.length)
        if nt in ("Integer", "Command", "Boolean", "Enumeration"):
            val = int.from_bytes(raw[:4], byteorder="big" if fi.endian == "BigEndian" else "little",
                                 signed=False)
            if nt == "Boolean":
                return bool(val)
            if nt == "Enumeration":
                # 枚举值不受 Converter 影响（枚举直接映射寄存器整数）
                sym = self.genicam.get_enum_entry(name, val)
                return sym if sym is not None else val
            # 整数节点若经 Converter 缩放（如 Gain_Int），折算到用户单位
            if fi.converter and fi.scale != 1.0:
                conv = (val - fi.offset) / fi.scale
                return int(round(conv)) if abs(conv - round(conv)) < 1e-6 else conv
            return val
        if nt == "Float":
            if fi.converter and fi.raw_kind == "int":
                # 经 Converter 映射到底层整数寄存器（如 Gain -> Gain_Int）
                rval = int.from_bytes(raw[:fi.length],
                                      byteorder="big" if fi.endian == "BigEndian" else "little",
                                      signed=False)
                return (rval - fi.offset) / fi.scale
            if fi.length == 4:
                val = struct.unpack(endian + "f", raw[:4])[0]
            else:
                val = struct.unpack(endian + "d", raw[:8])[0]
            if fi.converter and fi.scale != 1.0:
                return (val - fi.offset) / fi.scale
            return val
        return raw

    def set(self, name: str, value: Any) -> bool:
        """写一个 GenICam 特性值。Enum 可传符号名或整数。"""
        self._require_open()
        if self.genicam is None:
            raise VX500NodeError("GenICam XML not loaded")
        fi = self.genicam.feature_info(name)
        nt = fi.node_type
        if fi.address is None:
            raise VX500NodeError("node has no register address: %s" % name)
        endian = ">" if fi.endian == "BigEndian" else "<"
        byteorder = "big" if fi.endian == "BigEndian" else "little"
        if nt == "Enumeration" and isinstance(value, str):
            if value not in fi.enum_values:
                raise VX500NodeError("unknown enum value %s for %s" % (value, name))
            value = fi.enum_values[value]
        if nt == "Boolean":
            data = (1 if value else 0).to_bytes(fi.length, byteorder)
        elif nt in ("Integer", "Command", "Enumeration"):
            # 经 Converter 的整数节点：先做 FROM->TO 换算（如 Gain dB -> raw）
            if fi.converter and fi.scale != 1.0 and nt != "Enumeration":
                raw = int(round(float(value) * fi.scale + fi.offset))
                data = raw.to_bytes(fi.length, byteorder)
            else:
                data = int(value).to_bytes(fi.length, byteorder)
        elif nt == "Float":
            if fi.converter and fi.raw_kind == "int":
                # Gain 等：Float 用户值 -> 底层整数寄存器
                raw = int(round(float(value) * fi.scale + fi.offset))
                data = raw.to_bytes(fi.length, byteorder)
            else:
                data = struct.pack(endian + ("f" if fi.length == 4 else "d"), float(value))
        else:
            data = bytes(value) if isinstance(value, (bytes, bytearray)) else str(value).encode()
        return self.write_memory(fi.address, data)

    def execute(self, command_name: str) -> bool:
        """执行 GenICam Command 节点（如 AcquisitionStart）。"""
        fi = self.feature_info(command_name)
        if fi.node_type != "Command":
            raise VX500NodeError("%s is not a Command" % command_name)
        val = 1
        elem = self.genicam.nodes.get(command_name)
        if elem is not None:
            cv = elem.find("CommandValue")
            if cv is not None and cv.text:
                try:
                    val = int(cv.text, 0)
                except ValueError:
                    val = 1
        return self.set(command_name, val)

    # ---------- 原始寄存器 / 内存访问 ----------
    def read_reg(self, addr: int) -> int:
        self._require_open()
        return self.session.read_reg(addr, self.timeout)

    def write_reg(self, addr: int, value: int) -> bool:
        self._require_open()
        return self.session.write_reg(addr, value, self.timeout)

    def read_memory(self, addr: int, length: int) -> bytes:
        """用 CMD 0x84 读内存块（支持任意长度）。"""
        self._require_open()
        out = bytearray()
        cur = addr
        remaining = length
        while remaining > 0:
            n = min(remaining, 1460)
            cmd = GVCPCommand(CMD_WRITE_MEM, struct.pack(">II", cur, n),
                              self.session.next_reqid())
            ack = self.session.request(cmd, expect_ack=0x85, timeout=self.timeout)
            if len(ack.payload) < 4:
                raise VX500ProtocolError("empty memory read at 0x%x" % cur)
            data = ack.payload[4:]   # 跳过地址回显 4B
            out.extend(data[:n])
            cur += len(data)
            remaining -= len(data)
        return bytes(out)

    def write_memory(self, addr: int, data: bytes) -> bool:
        """用 CMD 0x86 (USER/WRITE_MEM) 写内存块。

        抓包逆向确认：SDK 写寄存器/内存用 CMD 0x86，成功 ack 为 0x87 或
        0x89（海康扩展，AcquisitionStart 等命令也回 0x89）。之前误用 0x84
        （READ_MEM）导致相机当成读取、ack 成功但寄存器不变。
        """
        self._require_open()
        off = 0
        while off < len(data):
            chunk = data[off:off + 1460]
            payload = struct.pack(">I", addr + off) + chunk
            cmd = GVCPCommand(CMD_USER, payload, self.session.next_reqid())
            self.session.request(cmd, expect_ack=(0x87, 0x89), timeout=self.timeout)
            off += len(chunk)
        return True

    # ---------- 取图 ----------
    def _start_stream_server(self) -> int:
        """在随机端口监听，等待相机反向连回。"""
        if self._stream_server is not None:
            return self._stream_port
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("0.0.0.0", 0))
        s.listen(2)
        s.settimeout(self.timeout)
        self._stream_server = s
        self._stream_port = s.getsockname()[1]
        return self._stream_port

    def _close_stream_server(self):
        if self._stream_server is not None:
            try:
                self._stream_server.close()
            finally:
                self._stream_server = None

    def _parse_jpeg_size(self, data: bytes):
        """从 JPEG SOF 标记解析宽高。"""
        i = 2
        while i < len(data) - 9:
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3):
                h = struct.unpack_from(">H", data, i + 5)[0]
                w = struct.unpack_from(">H", data, i + 7)[0]
                return w, h
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            if marker == 0xDA:  # SOS: 之后再无 SOF
                break
            if i + 4 <= len(data):
                seglen = struct.unpack_from(">H", data, i + 2)[0]
                i += 2 + seglen
            else:
                break
        return 0, 0

    def _read_one_frame(self, conn: socket.socket, index: int,
                        timeout: float = 8.0) -> Optional[Frame]:
        """从图像连接读一帧：96B '$gMp' 头 + JPEG（SOI..EOI）。"""
        conn.settimeout(timeout)
        buf = bytearray()
        deadline = time.monotonic() + timeout
        soi = -1
        eoi = -1
        # 收到 SOI 后再收到 EOI 即完成一帧
        while time.monotonic() < deadline:
            try:
                chunk = conn.recv(65536)
            except socket.timeout:
                break
            if not chunk:
                break
            buf.extend(chunk)
            if soi < 0:
                soi = buf.find(JPEG_SOI)
            if soi >= 0:
                eoi = buf.find(b"\xff\xd9", soi)
                if eoi >= 0:
                    eoi += 2
                    break
            if len(buf) > 16 * 1024 * 1024:   # 安全上限
                break
        if soi < 0:
            return None
        if eoi < 0:
            eoi = len(buf)
        header = bytes(buf[:soi])
        jpeg = bytes(buf[soi:eoi])
        w, h = self._parse_jpeg_size(jpeg)
        frame = Frame(jpeg=jpeg, width=w, height=h, index=index, header=header)
        self._last_frame = frame
        return frame

    # SDK 取图前的完整采集配置序列（抓包逆向 reqid 0x60-0x73）
    # 格式 (cmd, addr, value)；value=None 表示用图像端口，'IP' 表示本机 IP
    _ACQUIRE_SEQ = [
        (0x84, 0x03000024, 4),
        (0x84, 0x03100008, 4),
        (0x84, 0x03000020, 4),
        (0x86, 0x03100020, 0x4F87),
        (0x86, 0x03100000, 0x1C),
        (0x84, 0x03190000, 4),
        (0x84, 0x2001000C, 4),      # Width 相关
        (0x84, 0x20010010, 4),      # Height 相关
        (0x86, 0x0200103C, 0),
        (0x86, 0x02000024, 0),
        (0x84, 0x04000004, 4),
        (0x84, 0x04000008, 4),
        (0x86, 0x04000000, 0),
        (0x82, REG_STREAM_IP, "IP"),    # 图像目标 IP
        (0x82, REG_STREAM_PORT, "PORT"),  # 图像目标端口
        (0x86, 0x02FF001C, 1),      # AcquisitionStart
        (0x86, 0x02FF0020, 0),
    ]

    def _write_reg_ex(self, cmd: int, addr: int, value: int,
                      tolerant_acks=(0x83, 0x85, 0x87, 0x89)):
        """按 cmd 类型写寄存器，容忍多种成功 ACK。"""
        if cmd == 0x82:
            frame = GVCPCommand.write_reg(addr, value, self.session.next_reqid())
        else:
            frame = GVCPCommand(cmd, struct.pack(">II", addr, value),
                                self.session.next_reqid())
        ack = self.session.request(frame, expect_ack=cmd | 1, timeout=self.timeout)
        return ack

    def _configure_acquisition(self, port: int):
        """完整重放 SDK 采集配置（含图像端口/IP 与 AcquisitionStart）。"""
        local_ip_int = ip_to_int(self.session.local_ip)
        for cmd, addr, value in self._ACQUIRE_SEQ:
            if value == "PORT":
                value = port
            elif value == "IP":
                value = local_ip_int
            try:
                self._write_reg_ex(cmd, addr, value)
            except (VX500Timeout, VX500ProtocolError):
                # 个别寄存器可能被相机拒绝（如 ack 0x89），不阻断整体
                continue

    def _trigger(self):
        """TCP9003 发送取图触发帧。"""
        ch = TCPChannel(self.host, TRIGGER_PORT, timeout=self.timeout).connect()
        try:
            ch.send(TRIGGER_FRAME)
            try:
                ch.sock.recv(64)   # 相机回 ack + XML，读一点避免粘包
            except (socket.timeout, OSError):
                pass
        finally:
            ch.close()

    def grab(self, timeout: Optional[float] = None, count: int = 1) -> Frame:
        """取一帧（默认）。返回 Frame；frame.jpeg 为 JPEG 字节。"""
        self._require_open()
        timeout = timeout or max(self.timeout * 5, 5.0)
        frames = self.grab_many(count=count, timeout=timeout)
        if not frames:
            raise VX500Timeout("no frame received")
        return frames[0]

    def grab_many(self, count: int = 1, timeout: Optional[float] = None,
                  callback: Optional[Callable[[Frame], None]] = None) -> List[Frame]:
        """连续取 count 帧。"""
        self._require_open()
        timeout = timeout or max(self.timeout * 5, 5.0)
        port = self._start_stream_server()
        self._configure_acquisition(port)
        frames: List[Frame] = []
        try:
            self._trigger()
            self._stream_server.settimeout(timeout)
            for i in range(count):
                try:
                    conn, addr = self._stream_server.accept()
                except socket.timeout:
                    break
                try:
                    frame = self._read_one_frame(conn, self._frame_count, timeout=timeout)
                    if frame is not None:
                        frames.append(frame)
                        self._frame_count += 1
                        if callback:
                            callback(frame)
                finally:
                    conn.close()
        finally:
            self._close_stream_server()
        return frames

    def grab_stream(self, duration: float = 5.0,
                    callback: Optional[Callable[[Frame], None]] = None) -> List[Frame]:
        """连续采集 duration 秒。"""
        deadline = time.monotonic() + duration
        frames: List[Frame] = []
        while time.monotonic() < deadline:
            try:
                f = self.grab(timeout=max(0.5, deadline - time.monotonic()))
            except VX500Timeout:
                break
            frames.append(f)
            if callback:
                callback(f)
        return frames

    @staticmethod
    def save_frame(frame: Frame, path: str) -> str:
        return frame.save(path)

    # ---------- 便捷属性 ----------
    def _prop_get(self, name):
        return self.get(name)

    def _prop_set(self, name, value):
        return self.set(name, value)

    @property
    def width(self):
        try:
            return self.get("Width")
        except VX500Error:
            return 0

    @property
    def height(self):
        try:
            return self.get("Height")
        except VX500Error:
            return 0

    # ---------- 曝光控制 ----------
    @property
    def exposure_time(self):
        """曝光时间（微秒）。"""
        return self.get("ExposureTime")

    @exposure_time.setter
    def exposure_time(self, v):
        self.set("ExposureTime", v)

    @property
    def exposure_auto(self):
        """曝光模式：'off' / 'once' / 'continuous'。"""
        return self.get("ExposureAuto")

    @exposure_auto.setter
    def exposure_auto(self, v):
        self.set("ExposureAuto", v)

    def set_exposure_auto(self, enabled: bool):
        """兼容旧接口：开/关自动曝光。"""
        self.set("ExposureAuto", "continuous" if enabled else "off")

    # ---------- 增益控制 ----------
    @property
    def gain(self):
        """模拟增益（dB）。"""
        return self.get("Gain")

    @gain.setter
    def gain(self, v):
        self.set("Gain", v)

    @property
    def gain_auto(self):
        """自动增益：'off' / 'once' / 'continuous'。"""
        return self.get("GainMode")

    @gain_auto.setter
    def gain_auto(self, v):
        self.set("GainMode", v)

    # ---------- 光源控制 ----------
    @property
    def aiming_light(self):
        """瞄准/补光灯：'off' / 'noexposue_on' / 'on'。"""
        return self.get("AimingLight")

    @aiming_light.setter
    def aiming_light(self, v):
        self.set("AimingLight", v)

    @property
    def light(self):
        """光源别名，等同 aiming_light。"""
        return self.aiming_light

    @light.setter
    def light(self, v):
        self.aiming_light = v

    def light_on(self, no_exposure: bool = False):
        self.set("AimingLight", "noexposue_on" if no_exposure else "on")

    def light_off(self):
        self.set("AimingLight", "off")

    # ---- 多路光源（上/下/左/右/四角/中/全）单独控制 ----
    LIGHT_CHANNELS = ("up", "down", "left", "right", "left_up", "left_down",
                      "right_up", "right_down", "mid", "all")

    @property
    def lighting_channel(self):
        """当前选中的光源通道（up/down/.../all）。"""
        return self.get("LightingSelect")

    @lighting_channel.setter
    def lighting_channel(self, ch):
        if isinstance(ch, str) and ch not in self.LIGHT_CHANNELS:
            raise VX500NodeError("unknown light channel %s" % ch)
        self.set("LightingSelect", ch)

    def select_light(self, channel):
        """选通单路光源：up/down/left/right/left_up/left_down/right_up/right_down/mid/all。"""
        self.set("LightingSelect", channel)
        return self.get("LightingSelect")

    @property
    def lighting_enabled(self):
        return bool(self.get("LightingEnable"))

    @lighting_enabled.setter
    def lighting_enabled(self, enabled):
        self.set("LightingEnable", bool(enabled))

    @property
    def lighting_duration(self):
        """光源点亮时长（µs）。"""
        return self.get("LightingDuration")

    @lighting_duration.setter
    def lighting_duration(self, us):
        self.set("LightingDuration", int(us))

    @property
    def lighting_flash_delay(self):
        """频闪延时（µs）。"""
        return self.get("LightingFlashDelay")

    @lighting_flash_delay.setter
    def lighting_flash_delay(self, us):
        self.set("LightingFlashDelay", int(us))

    @property
    def flash_mode(self):
        """频闪模式：flash_strobe/flash_long/flash_long_600w。"""
        return self.get("FlashMode")

    @flash_mode.setter
    def flash_mode(self, mode):
        self.set("FlashMode", mode)

    def light_on_channel(self, channel, duration=None, enabled=True):
        """一步到位：选通单路光源 + 使能 +（可选）设置时长。"""
        self.set("LightingSelect", channel)
        if duration is not None:
            self.set("LightingDuration", int(duration))
        self.set("LightingEnable", bool(enabled))

    def light_channels(self):
        """返回全部可选光源通道名。"""
        fi = self.feature_info("LightingSelect")
        return list(fi.enum_values.keys())

    # ---------- 对焦控制 ----------
    @property
    def focus_position(self):
        """当前对焦位置（只读反馈）。"""
        return self.get("FocusPosition")

    @property
    def focus_state(self):
        """对焦状态（只读反馈）。"""
        return self.get("FocusState")

    @property
    def focus_step(self):
        """手动对焦步长。"""
        return self.get("FocusStep")

    @focus_step.setter
    def focus_step(self, v):
        self.set("FocusStep", v)

    def focus_move(self, steps: int):
        """手动移动对焦到指定步数（写 FocusPositive）。"""
        self.set("FocusPositive", int(steps))

    def auto_focus(self) -> bool:
        """执行一次自动对焦。"""
        return self.execute("AutoFocus")

    def focus_reset(self) -> bool:
        """对焦回到默认位置。"""
        return self.execute("FocusDefaultPos")

    def __repr__(self):
        return "<VX500Camera %s %s>" % (self.host or "<unset>",
                                        "open" if self._opened else "closed")
