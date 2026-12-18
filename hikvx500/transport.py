# -*- coding: utf-8 -*-
"""网络传输层：GVCP UDP 会话、发现、TCP 控制/图像通道。

纯标准库 socket 实现，跨平台。
"""

import socket
import threading
import struct
import time
from typing import Optional, Tuple

from .protocol import (
    GVCPCommand, GVCPAck, DeviceInfo, parse_discovery_ack,
    CMD_READ_REG, CMD_WRITE_REG, CMD_WRITE_MEM, CMD_USER,
)
from .errors import VX500Timeout, VX500ProtocolError

DEFAULT_PORT_CONTROL = 3966     # 相机 GVCP 命令端口
DEFAULT_PORT_DISCOVERY = 3956   # 标准 GVCP 发现端口（相机也监听 3966/3976）
DISCOVERY_REPLY_PORTS = (3956, 3966, 3976)


class GVCPSession:
    """到一个相机的 UDP GVCP 会话，负责请求-响应配对与重试。

    每次请求带唯一递增 reqid，等待 ack 中相同 reqid 的响应。
    """

    def __init__(self, host: str, port: int = DEFAULT_PORT_CONTROL,
                 timeout: float = 1.0, retries: int = 3):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.retries = retries
        self._sock: Optional[socket.socket] = None
        self._reqid = 1
        self._lock = threading.Lock()

    def open(self):
        if self._sock is not None:
            return
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.settimeout(self.timeout)
        # connect UDP（不实际发包）以获得正确的本地 IP/端口，SDK 也是这样
        self._sock.connect((self.host, self.port))

    def close(self):
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None

    @property
    def local_port(self) -> int:
        if self._sock is None:
            return 0
        return self._sock.getsockname()[1]

    @property
    def local_ip(self) -> str:
        if self._sock is None:
            return ""
        return self._sock.getsockname()[0]

    def next_reqid(self) -> int:
        with self._lock:
            self._reqid = (self._reqid + 1) & 0xFFFF
            if self._reqid == 0:
                self._reqid = 1
            return self._reqid

    def request(self, cmd: GVCPCommand, expect_ack: Optional[int] = None,
                timeout: Optional[float] = None, retries: Optional[int] = None) -> GVCPAck:
        """发送命令并等待匹配 reqid 的响应。

        expect_ack: 期望的 ACK 码（如 0x83）；None 表示 CMD|1。
                    也可传 int 集合/列表，表示接受其中任意一个（海康写操作
                    会回 0x87 或 0x89）。
        """
        if self._sock is None:
            raise VX500ProtocolError("session not open")
        retries = self.retries if retries is None else retries
        timeout = self.timeout if timeout is None else timeout
        if expect_ack is None:
            expect_ack = cmd.command | 0x01
        accept = set(expect_ack) if isinstance(expect_ack, (set, list, tuple, frozenset)) else {expect_ack}
        pkt = cmd.pack()
        last_err = None
        old_timeout = self._sock.gettimeout()
        self._sock.settimeout(timeout)
        try:
            for attempt in range(retries + 1):
                try:
                    self._sock.send(pkt)
                except OSError as e:
                    last_err = e
                    continue
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    try:
                        data, addr = self._sock.recvfrom(65535)
                    except socket.timeout:
                        break
                    if addr[0] != self.host:
                        continue
                    try:
                        ack = GVCPAck.parse(data)
                    except ValueError:
                        continue
                    if ack.reqid != cmd.reqid:
                        continue
                    if ack.ack not in accept:
                        # 收到匹配的 reqid 但 ACK 码不同 → 协议错误
                        raise VX500ProtocolError(
                            "unexpected ack 0x%04x (expected %s) for %r"
                            % (ack.ack, "/".join("0x%04x" % a for a in sorted(accept)), cmd),
                            status=ack.ack, command=cmd.command)
                    return ack
        finally:
            self._sock.settimeout(old_timeout)
        raise VX500Timeout(
            "no ack for %r after %d retries" % (cmd, retries)) from last_err

    def read_reg(self, addr: int, timeout: Optional[float] = None) -> int:
        cmd = GVCPCommand.read_reg(addr, self.next_reqid())
        ack = self.request(cmd, expect_ack=0x81, timeout=timeout)
        return ack.value_u32()

    def write_reg(self, addr: int, value: int, timeout: Optional[float] = None) -> bool:
        cmd = GVCPCommand.write_reg(addr, value, self.next_reqid())
        self.request(cmd, expect_ack=0x83, timeout=timeout)
        return True

    def user_cmd(self, payload: bytes, expect_ack: int = 0x87,
                 timeout: Optional[float] = None) -> GVCPAck:
        cmd = GVCPCommand(CMD_USER, payload, self.next_reqid())
        return self.request(cmd, expect_ack=expect_ack, timeout=timeout)

    def raw_request(self, cmd: GVCPCommand, expect_ack: int,
                    timeout: Optional[float] = None) -> GVCPAck:
        return self.request(cmd, expect_ack=expect_ack, timeout=timeout)


def discover(timeout: float = 2.0, target: str = "255.255.255.255",
             port: int = DEFAULT_PORT_DISCOVERY) -> list:
    """广播 GVCP DISCOVERY_CMD，返回发现到的设备列表。

    VX500 同时监听 3956/3966/3976，ACK 会从这些端口回送。
    """
    results = []
    seen = set()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("0.0.0.0", 0))
    pkt = GVCPCommand.discovery(0x0001).pack()
    try:
        sock.sendto(pkt, (target, port))
        # 也向 3966 发一次（VX500 主命令口）
        try:
            sock.sendto(pkt, (target, 3966))
        except OSError:
            pass
        sock.settimeout(0.3)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            info = parse_discovery_ack(data)
            if info is None:
                continue
            if not info.ip:
                info.ip = addr[0]
            key = (info.ip, info.mac)
            if key in seen:
                continue
            seen.add(key)
            results.append(info)
    finally:
        sock.close()
    return results


def discover_one(timeout: float = 2.0) -> Optional[DeviceInfo]:
    """返回第一台发现的设备，没有则 None。"""
    devs = discover(timeout)
    return devs[0] if devs else None


class TCPChannel:
    """TCP 通道封装（用于控制口 9003 或图像回传）。"""

    def __init__(self, host: str, port: int, timeout: float = 5.0):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.sock: Optional[socket.socket] = None

    def connect(self):
        s = socket.create_connection((self.host, self.port), timeout=self.timeout)
        s.settimeout(self.timeout)
        self.sock = s
        return self

    def send(self, data: bytes):
        if not self.sock:
            raise VX500ProtocolError("tcp not connected")
        self.sock.sendall(data)

    def recv_exact(self, n: int) -> bytes:
        if not self.sock:
            raise VX500ProtocolError("tcp not connected")
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise VX500ProtocolError("tcp closed while recv")
            buf.extend(chunk)
        return bytes(buf)

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            finally:
                self.sock = None
