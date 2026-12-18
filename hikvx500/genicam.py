# -*- coding: utf-8 -*-
"""GenICam XML 节点解析与访问.

解析相机下发的 GenICam XML（Hikrobot_Smart_Device_Profile_1_V1_0_0.xml，约 1.6MB），
构建节点索引，把高层节点（Integer/Float/Enumeration/Boolean/Command）的
读写解析成底层寄存器访问（IntReg/FloatReg/MaskedIntReg -> pAddress）。

抓包得到的 XML 尾部被取图打断而截断，因此使用**正则解析**而非严格 XML 解析器，
对不完整文档鲁棒。支持任意官方 app 可控制节点。
"""

import re
import struct
from dataclasses import dataclass, field
from typing import Optional, Dict, Any, List

from .errors import VX500NodeError

NODE_TYPES = ("Integer", "IntReg", "Float", "FloatReg", "Enumeration", "EnumEntry",
              "Boolean", "Command", "MaskedIntReg", "StringReg", "Register",
              "Converter", "IntConverter", "SwissKnife")


@dataclass
class FeatureInfo:
    """一个可访问特性（节点）的元信息。"""
    name: str
    node_type: str
    display_name: str = ""
    access: str = ""
    address: Optional[int] = None
    length: int = 4
    endian: str = "BigEndian"
    minimum: Optional[int] = None
    maximum: Optional[int] = None
    enum_values: Dict[str, int] = field(default_factory=dict)
    tooltip: str = ""
    # GenICam Converter/SwissKnife 换算链：
    #   写：raw = value * scale + offset   (FormulaTo: FROM->TO)
    #   读：value = raw / scale - offset/scale (FormulaFrom: TO->FROM)
    # 仅支持线性 `FROM*c` / `FROM/c` / `FROM+c` 形式，复杂公式时 scale=1。
    scale: float = 1.0
    offset: float = 0.0
    converter: str = ""
    raw_kind: str = ""   # 底层寄存器数值类型：'int' 或 'float'

    def __str__(self):
        bits = ["%s(%s)" % (self.name, self.node_type)]
        if self.address is not None:
            bits.append("@0x%x" % self.address)
        if self.access:
            bits.append(self.access)
        if self.minimum is not None or self.maximum is not None:
            bits.append("[%s,%s]" % (self.minimum, self.maximum))
        return " ".join(bits)


class _LiteElement:
    """轻量元素对象，提供 ElementTree 兼容的 get/find/findall/text 接口。"""

    def __init__(self, tag):
        self.tag = tag
        self.attrib: Dict[str, str] = {}
        self.text: Optional[str] = None
        self._children: List["_LiteElement"] = []

    def set(self, k, v):
        self.attrib[k] = v

    def get(self, k, default=None):
        return self.attrib.get(k, default)

    def append(self, child):
        self._children.append(child)

    def find(self, tag):
        for c in self._children:
            if c.tag == tag:
                return c
        return None

    def findall(self, tag):
        return [c for c in self._children if c.tag == tag]


class GenICamNode:
    """GenICam 节点树：正则解析 XML，提供节点解析和寄存器地址计算。

    本类不直接做 IO；读写由 camera.py 结合 GVCPSession 完成。
    """

    def __init__(self, xml_bytes: bytes):
        self.xml = xml_bytes
        self.nodes: Dict[str, _LiteElement] = {}
        self.node_types: Dict[str, str] = {}
        self._parse(xml_bytes)

    @classmethod
    def from_zip_deflate(cls, blob: bytes) -> "GenICamNode":
        """从抓包重组的 zip 数据（可能缺 central directory）解压 XML。"""
        import zlib
        if blob[:4] == b"PK\x03\x04":
            fnl, exl = struct.unpack_from("<HH", blob, 26)
            start = 30 + fnl + exl
        else:
            start = 0
        d = zlib.decompressobj(-15)
        xml = d.decompress(blob[start:])
        if b"<RegisterDescription" not in xml and b"<Integer" not in xml[:20000] \
                and b"<NodeMap" not in xml:
            raise VX500NodeError("decompressed data is not GenICam XML")
        return cls(xml)

    def _parse(self, xml_bytes: bytes):
        text = xml_bytes.decode("utf-8", "replace")
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
        # 移除注释，避免干扰
        text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
        for nt in NODE_TYPES:
            pat = re.compile(r"<%s\b([^>]*)>(.*?)</%s\s*>" % (nt, nt), re.S)
            for m in pat.finditer(text):
                attrs, body = m.group(1), m.group(2)
                nm = re.search(r'\bName\s*=\s*["\']([^"\']+)["\']', attrs)
                if not nm:
                    continue
                name = nm.group(1)
                if name in self.nodes:
                    continue
                self.nodes[name] = self._make_elem(nt, attrs, body)
                self.node_types[name] = nt

    @staticmethod
    def _make_elem(tag: str, attrs: str, body: str) -> _LiteElement:
        elem = _LiteElement(tag)
        for k, v in re.findall(r'([\w:.-]+)\s*=\s*["\']([^"\']*)["\']', attrs):
            elem.set(k, v)
        # 子元素：<Tag attrs>text</Tag> 或 <Tag attrs/>
        for m in re.finditer(r"<([\w:.-]+)([^>]*?)(?:/>|>(.*?)</\1\s*>)", body, re.S):
            child = _LiteElement(m.group(1))
            for k, v in re.findall(r'([\w:.-]+)\s*=\s*["\']([^"\']*)["\']', m.group(2)):
                child.set(k, v)
            inner = m.group(3)
            if inner is not None:
                child.text = inner.strip()
                # 对 EnumEntry 等含子元素的节点递归解析一层（提取内部 <Value> 等）
                if "<" in inner:
                    for im in re.finditer(r"<([\w:.-]+)([^>]*?)(?:/>|>(.*?)</\1\s*>)", inner, re.S):
                        sub = _LiteElement(im.group(1))
                        for k, v in re.findall(r'([\w:.-]+)\s*=\s*["\']([^"\']*)["\']', im.group(2)):
                            sub.set(k, v)
                        if im.group(3) is not None:
                            sub.text = im.group(3).strip()
                        child.append(sub)
                    child.text = None   # 有子元素时清空 text
            elem.append(child)
        return elem

    def __contains__(self, name: str) -> bool:
        return name in self.nodes

    def __len__(self):
        return len(self.nodes)

    def node_type(self, name: str) -> str:
        if name not in self.nodes:
            raise VX500NodeError("node not found: %s" % name)
        return self.node_types[name]

    def _text(self, name: str, child: str) -> Optional[str]:
        elem = self.nodes.get(name)
        if elem is None:
            return None
        c = elem.find(child)
        return c.text if c is not None and c.text else None

    @staticmethod
    def _parse_int(s: Optional[str]) -> Optional[int]:
        if s is None:
            return None
        s = s.strip()
        try:
            return int(s, 16) if s.lower().startswith("0x") else int(s, 10)
        except ValueError:
            m = re.match(r"^\s*([+-]?\d+)", s)
            return int(m.group(1)) if m else None

    def _resolve_value_node(self, name: str, visited=None) -> Optional[str]:
        if visited is None:
            visited = set()
        if name in visited:
            return None
        if name not in self.nodes:
            # 回退：<Name>_Reg 约定（如 ExposureTime -> ExposureTime_Reg）
            fb = name + "_Reg"
            if fb in self.nodes:
                return fb
            return None
        visited.add(name)
        nt = self.node_types.get(name, "")
        if nt in ("IntReg", "FloatReg", "MaskedIntReg", "Register"):
            return name
        for tag in ("pValue", "pFeature"):
            ref = self._text(name, tag)
            if ref and ref in self.nodes:
                deeper = self._resolve_value_node(ref, visited)
                if deeper:
                    return deeper
        # 最后回退到 <Name>_Reg
        fb = name + "_Reg"
        if fb in self.nodes:
            return fb
        return None

    @staticmethod
    def _parse_linear_formula(formula: Optional[str]) -> Optional[tuple]:
        """解析 GenICam 线性公式 `FROM*100` / `FROM/100` / `FROM+5` / `FROM`。

        返回 (scale, offset) 表示 TO = FROM*scale + offset；不支持时返回 None。
        """
        if not formula:
            return None
        s = formula.strip().replace(" ", "")
        # 统一变量名为 X
        s = re.sub(r"\b(FROM|TO|VALUE)\b", "X", s, flags=re.I)
        # X*c  或  c*X
        m = re.fullmatch(r"X\*([+-]?\d+(?:\.\d+)?)", s)
        if m:
            return (float(m.group(1)), 0.0)
        m = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)\*X", s)
        if m:
            return (float(m.group(1)), 0.0)
        # X/c
        m = re.fullmatch(r"X/([+-]?\d+(?:\.\d+)?)", s)
        if m:
            c = float(m.group(1))
            return (1.0 / c, 0.0) if c else None
        # X+c / X-c
        m = re.fullmatch(r"X([+-]\d+(?:\.\d+)?)", s)
        if m:
            return (1.0, float(m.group(1)))
        # 纯 X
        if s == "X":
            return (1.0, 0.0)
        return None

    def _conversion_chain(self, name: str) -> tuple:
        """返回 (total_scale, total_offset, conv_names)：沿 pValue 链把所有
        Converter/SwissKnife 的 FormulaTo 线性变换累积起来。

        写路径使用 FormulaTo（高层值 -> 寄存器原始值）。
        """
        scale, offset, names = 1.0, 0.0, []
        visited = set()
        cur = name
        while cur and cur not in visited:
            visited.add(cur)
            nt = self.node_types.get(cur, "")
            if nt in ("Converter", "IntConverter", "SwissKnife"):
                frm = self._text(cur, "FormulaTo")
                lin = self._parse_linear_formula(frm)
                names.append(cur)
                if lin:
                    # 组合：new_to = lin(old_to) = old_to*s + o
                    scale = scale * lin[0]
                    offset = offset * lin[0] + lin[1]
            ref = self._text(cur, "pValue") or self._text(cur, "pVariable")
            cur = ref if ref in self.nodes else None
        return scale, offset, names

    def _resolve_address(self, reg_name: str, visited=None) -> Optional[int]:
        if visited is None:
            visited = set()
        if reg_name in visited or reg_name not in self.nodes:
            return None
        visited.add(reg_name)
        addr_txt = self._text(reg_name, "Address")
        if addr_txt is not None:
            v = self._parse_int(addr_txt)
            if v is not None:
                return v
        ref = self._text(reg_name, "pAddress")
        if ref and ref in self.nodes:
            vt = self._text(ref, "Value")
            if vt is not None:
                return self._parse_int(vt)
        return None

    def feature_info(self, name: str) -> FeatureInfo:
        if name not in self.nodes:
            raise VX500NodeError("node not found: %s" % name)
        nt = self.node_types[name]
        fi = FeatureInfo(name=name, node_type=nt)
        fi.display_name = self._text(name, "DisplayName") or ""
        fi.access = self._text(name, "AccessMode") or ""
        fi.tooltip = self._text(name, "ToolTip") or ""

        reg = name
        if nt in ("Integer", "Float", "Enumeration", "Boolean", "Command"):
            resolved = self._resolve_value_node(name)
            if resolved:
                reg = resolved
        rnt = self.node_types.get(reg, nt)
        fi.raw_kind = "float" if rnt in ("FloatReg",) else "int"
        if rnt in ("IntReg", "FloatReg", "MaskedIntReg", "Register"):
            fi.address = self._resolve_address(reg)
            ln = self._text(reg, "Length")
            fi.length = self._parse_int(ln) or 4
            fi.endian = self._text(reg, "Endianess") or "BigEndian"
            if not fi.access:
                fi.access = self._text(reg, "AccessMode") or ""
        elif self._text(name, "Value") is not None:
            fi.minimum = fi.maximum = self._parse_int(self._text(name, "Value"))

        # Integer 的 Min/Max（可能指向常量 Integer 节点）
        for pchild, attr in (("pMin", "minimum"), ("pMax", "maximum")):
            ref = self._text(name, pchild)
            if ref and ref in self.nodes:
                vt = self._text(ref, "Value")
                if vt is not None:
                    setattr(fi, attr, self._parse_int(vt))
        mn, mx = self._text(name, "Min"), self._text(name, "Max")
        if mn and fi.minimum is None:
            fi.minimum = self._parse_int(mn)
        if mx and fi.maximum is None:
            fi.maximum = self._parse_int(mx)

        # Converter/SwissKnife 换算链（Gain、Focus 等 float/整数缩放节点）
        sc, off, convs = self._conversion_chain(name)
        fi.scale, fi.offset = sc, off
        fi.converter = ",".join(convs)

        # 换算节点的值域也要按 scale 折算到用户单位（如 Gain dB）
        for pchild, attr in (("pMin", "minimum"), ("pMax", "maximum")):
            if convs and sc and fi.address is not None:
                ref = self._text(name, pchild)
                if ref and ref in self.nodes:
                    vt = self._text(ref, "Value")
                    if vt is not None:
                        raw = self._parse_int(vt)
                        if raw is not None:
                            setattr(fi, attr, raw / sc + off)

        # Enumeration 的 EnumEntry（注意 EnumEntry 节点也在 self.nodes 中）
        if nt == "Enumeration":
            elem = self.nodes[name]
            for e in elem.findall("EnumEntry"):
                # EnumEntry 以 <EnumEntry Name="X"><Value>N</Value> 形式，通常内联
                en = e.get("Name")
                v = None
                vc = e.find("Value")
                if vc is not None and vc.text:
                    v = self._parse_int(vc.text)
                if en and v is not None:
                    fi.enum_values[en] = v
            # 另一种写法：EnumEntry 是独立节点，通过 <EnumEntry Name> 引用
            if not fi.enum_values:
                for en, ent in self.nodes.items():
                    if self.node_types.get(en) == "EnumEntry" and self._text(en, "Value"):
                        # 需确认归属：简化为收集所有同名前缀
                        pass
        return fi

    def list_features(self, node_type: Optional[str] = None,
                      readable_only: bool = False) -> List[FeatureInfo]:
        out = []
        for name in sorted(self.nodes):
            nt = self.node_types.get(name, "")
            if nt not in ("Integer", "Float", "Enumeration", "Boolean", "Command"):
                continue
            if name.endswith("_Reg") or name.endswith("_RegAddr") or name.endswith("_Int"):
                continue
            if node_type and nt != node_type:
                continue
            fi = self.feature_info(name)
            if readable_only and "R" not in fi.access:
                continue
            out.append(fi)
        return out

    def get_enum_entry(self, enum_name: str, value: int) -> Optional[str]:
        fi = self.feature_info(enum_name)
        for k, v in fi.enum_values.items():
            if v == value:
                return k
        return None
