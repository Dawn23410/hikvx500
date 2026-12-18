# -*- coding: utf-8 -*-
"""离线单元测试：不依赖相机，用抓包真实字节验证协议与 GenICam 解析。"""
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hikvx500.protocol import (
    GVCPCommand, GVCPAck, parse_discovery_ack, ip_to_int, int_to_ip,
    CMD_READ_REG, CMD_WRITE_REG, CMD_USER, REG_HOST_IP, REG_STREAM_PORT,
)
from hikvx500.genicam import GenICamNode

# 测试向量使用固定字符串，不引用任何真实设备口令的哈希值。
TEST_USER = "Admin"
TEST_PWD_MD5 = "0123456789abcdef0123456789abcdef"


def test_login_frame():
    cmd = GVCPCommand.login(TEST_USER, TEST_PWD_MD5, reqid=2)
    pkt = cmd.pack()
    user = TEST_USER.encode("ascii").ljust(16, b"\x00")
    pwd = TEST_PWD_MD5.encode("ascii")
    expect = (bytes.fromhex("4201008600380002" "00000a0000000001")
              + user + pwd)
    assert pkt == expect, "login frame mismatch:\n got %s\n exp %s" % (pkt.hex(), expect.hex())
    print("[OK] login frame layout")


def test_write_reg_frame():
    cmd = GVCPCommand.write_reg(REG_HOST_IP, ip_to_int("192.168.1.100"), reqid=4)
    pkt = cmd.pack()
    assert pkt.hex() == "420100820008000400000b10c0a80164", pkt.hex()
    print("[OK] write_reg frame layout")


def test_read_reg_frame():
    cmd = GVCPCommand.read_reg(0x934, reqid=3)
    assert cmd.pack().hex() == "420100800004000300000934"
    print("[OK] read_reg frame matches captured bytes")


def test_ack_parse():
    data = bytes.fromhex("000000870004000200000034")
    ack = GVCPAck.parse(data)
    assert ack.ack == 0x87 and ack.reqid == 2 and ack.value_u32() == 0x34
    print("[OK] login ACK parsed:", ack)


def test_discovery_ack():
    # 使用合成的 MAC 测试向量，非真实设备地址。
    data = bytes.fromhex(
        "0000000300f800010001000200000001"
        "0000aabbccddeeff0000000700000005")
    info = parse_discovery_ack(data)
    assert info is not None and info.mac == "aa:bb:cc:dd:ee:ff", info
    print("[OK] discovery ACK parsed:", info)


def test_ip_roundtrip():
    assert int_to_ip(ip_to_int("192.168.1.100")) == "192.168.1.100"
    print("[OK] ip roundtrip")


def test_genicam_parse():
    # 可选：用 HIKVX500_GENICAM_XML 指向本机导出的 XML 做解析验证。
    path = os.environ.get("HIKVX500_GENICAM_XML")
    if not path or not os.path.exists(path):
        print("[SKIP] genicam XML not provided (set HIKVX500_GENICAM_XML)")
        return
    xml = open(path, "rb").read()
    gc = GenICamNode(xml)
    assert len(gc) > 100, len(gc)
    print("[OK] GenICam parsed, nodes =", len(gc))


def test_genicam_from_zip():
    # 可选：用 HIKVX500_GENICAM_ZIP 指向本机导出的 raw-deflate blob 验证。
    path = os.environ.get("HIKVX500_GENICAM_ZIP")
    if not path or not os.path.exists(path):
        print("[SKIP] genicam zip not provided (set HIKVX500_GENICAM_ZIP)")
        return
    blob = open(path, "rb").read()
    gc = GenICamNode.from_zip_deflate(blob)
    assert len(gc) > 100, len(gc)
    print("[OK] GenICam from raw-deflate zip, nodes =", len(gc))


if __name__ == "__main__":
    test_login_frame()
    test_write_reg_frame()
    test_read_reg_frame()
    test_ack_parse()
    test_discovery_ack()
    test_ip_roundtrip()
    test_genicam_parse()
    test_genicam_from_zip()
    print("\n=== ALL OFFLINE TESTS PASSED ===")
