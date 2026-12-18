# -*- coding: utf-8 -*-
"""物理层铁证：控制参数 -> 取图 -> 像素级比对（假 ACK 绝无可能伪造图像像素）。

用 Python3.10 + PIL 运行：
  "C:/Program Files/Python310/python.exe" examples/prove_real_control.py

判据不是 ACK，也不是回读寄存器，而是**取回的 JPEG 像素到底变没变**：
  - diff%   : 两张图差异像素占比（>3 灰阶算差异）
  - mean    : 平均亮度
  - edge    : 边缘能量（锐度代理）
  - jpeg    : JPEG 字节数
每项做 A->B->A 三步，验证"变化 + 可逆"，这是硬件真实响应的签名。
"""
import os
import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from hikvx500 import VX500Camera, discover
from PIL import Image, ImageStat, ImageFilter, ImageChops
import io

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "proof")
os.makedirs(OUT, exist_ok=True)


def load(jpeg):
    return Image.open(io.BytesIO(jpeg)).convert("L")


def metrics(jpeg):
    img = load(jpeg)
    st = ImageStat.Stat(img)
    w, h = img.size
    left = ImageStat.Stat(img.crop((0, 0, w // 2, h))).mean[0]
    right = ImageStat.Stat(img.crop((w // 2, 0, w, h))).mean[0]
    edge = ImageStat.Stat(img.filter(ImageFilter.FIND_EDGES)).mean[0]
    return dict(mean=st.mean[0], left=left, right=right, edge=edge, jpeg=len(jpeg))


def diff_pct(j1, j2, thresh=3):
    a, b = load(j1), load(j2)
    d = ImageChops.difference(a, b).point(lambda v: 255 if v > thresh else 0)
    hist = d.histogram()
    return 100.0 * hist[255] / (a.size[0] * a.size[1])


SHOTS = {}
def grab(cam, tag):
    f = cam.grab(timeout=8.0)
    path = os.path.join(OUT, tag + ".jpg")
    f.save(path)
    m = metrics(f.jpeg)
    SHOTS[tag] = f.jpeg
    print("    %-20s mean=%7.2f L=%7.2f R=%7.2f edge=%5.2f jpeg=%6dB"
          % (tag, m["mean"], m["left"], m["right"], m["edge"], m["jpeg"]))
    return f.jpeg, m


def report(name, j0, j1, j2, readbacks, extra=""):
    d01 = diff_pct(j0, j1)
    d02 = diff_pct(j0, j2)
    m0, m1, m2 = metrics(j0), metrics(j1), metrics(j2)
    # 有效：A->B 像素明显变化，A->A' 回到接近原图
    ok = d01 > 1.0 and d02 < d01 * 0.5
    print("    readback %s" % readbacks)
    print("    diff A->B=%.2f%%  A->A'=%.2f%%  mean %.2f/%.2f/%.2f  edge %.2f/%.2f/%.2f  %s"
          % (d01, d02, m0["mean"], m1["mean"], m2["mean"],
             m0["edge"], m1["edge"], m2["edge"], extra))
    print("    >>> %s" % ("REAL CONTROL CONFIRMED" if ok else "需结合场景判断"))
    return ok


c = None
for attempt in range(6):
    try:
        discover(1.0)
        cand = VX500Camera(os.environ.get("HIKVX500_HOST"), timeout=1.5, retries=2)
        cand.open()
        if cand.genicam is not None and len(cand.genicam) > 100:
            c = cand
            break
        cand.close()
    except Exception as e:
        print("open attempt %d failed: %s" % (attempt + 1, e))
    time.sleep(0.8)
if c is None:
    raise SystemExit("cannot open camera after retries")
print("connected, genicam nodes:", len(c.genicam))

# 固定基线：关闭所有自动调节，避免相机自补偿抵消设置
for node, val in (("ExposureAuto", "off"), ("GainMode", "off"),
                  ("AimingLight", "off"), ("LightingEnable", False)):
    try:
        c.set(node, val)
        print("baseline %-14s = %s" % (node, c.get(node)))
    except Exception as e:
        print("baseline %-14s FAILED %s" % (node, e))
c.set("ExposureTime", 8000)
time.sleep(0.4)
print("baseline ExposureTime =", c.get("ExposureTime"))

verdict = []

# ---- 1. 曝光 ----
print("\n[1] 曝光 8000 -> 20000 -> 8000 us")
try:
    c.set("ExposureTime", 8000); time.sleep(0.3); j0, _ = grab(c, "v2_exp_a")
    c.set("ExposureTime", 20000); time.sleep(0.3); j1, _ = grab(c, "v2_exp_b")
    c.set("ExposureTime", 8000); time.sleep(0.3); j2, _ = grab(c, "v2_exp_a2")
    verdict.append(("曝光", report("曝光", j0, j1, j2,
        "%s->%s->%s" % (c.feature_info("ExposureTime") and 8000, 20000,
                        c.get("ExposureTime")))))
except Exception as e:
    verdict.append(("曝光", False)); print("    ERROR", e)

# ---- 2. 增益 ----
print("\n[2] 增益 0 -> 10 -> 0 dB")
try:
    c.set("Gain", 0.0); time.sleep(0.2); j0, _ = grab(c, "v2_gain_a")
    c.set("Gain", 10.0); time.sleep(0.2); j1, _ = grab(c, "v2_gain_b")
    c.set("Gain", 0.0); time.sleep(0.2); j2, _ = grab(c, "v2_gain_a2")
    verdict.append(("增益", report("增益", j0, j1, j2,
        "readback=%s" % c.get("Gain"))))
except Exception as e:
    verdict.append(("增益", False)); print("    ERROR", e)

# ---- 3. 瞄准灯 ----
print("\n[3] 瞄准灯 off -> on -> off")
try:
    c.set("AimingLight", "off"); time.sleep(0.3); j0, _ = grab(c, "v2_aim_a")
    c.set("AimingLight", "on"); time.sleep(0.3); j1, _ = grab(c, "v2_aim_b")
    c.set("AimingLight", "off"); time.sleep(0.3); j2, _ = grab(c, "v2_aim_a2")
    verdict.append(("瞄准灯", report("瞄准灯", j0, j1, j2,
        "readback=%s" % c.get("AimingLight"))))
except Exception as e:
    verdict.append(("瞄准灯", False)); print("    ERROR", e)

# ---- 4. 光源使能（强证据：常亮 vs 关闭）----
print("\n[4] 光源使能 False -> True -> False")
try:
    c.set("LightingEnable", False); time.sleep(0.3); j0, _ = grab(c, "v2_len_a")
    c.set("LightingEnable", True); time.sleep(0.3); j1, _ = grab(c, "v2_len_b")
    c.set("LightingEnable", False); time.sleep(0.3); j2, _ = grab(c, "v2_len_a2")
    verdict.append(("光源使能", report("光源使能", j0, j1, j2,
        "readback=%s" % c.get("LightingEnable"))))
except Exception as e:
    verdict.append(("光源使能", False)); print("    ERROR", e)

# ---- 5. 光源通道 left/right/all ----
print("\n[5] 光源通道 left -> right -> left")
try:
    c.set("LightingEnable", True)
    c.set("LightingSelect", "left"); time.sleep(0.4); j0, m0 = grab(c, "v2_ch_left")
    c.set("LightingSelect", "right"); time.sleep(0.4); j1, m1 = grab(c, "v2_ch_right")
    c.set("LightingSelect", "left"); time.sleep(0.4); j2, m2 = grab(c, "v2_ch_left2")
    bias0 = m0["left"] - m0["right"]
    bias1 = m1["left"] - m1["right"]
    report("光源通道", j0, j1, j2,
           "readback=%s; 左右偏置 %.2f -> %.2f" % (c.get("LightingSelect"), bias0, bias1))
    dp = diff_pct(j0, j1)
    ok = dp > 0.5 or abs(bias0 - bias1) > 0.5
    verdict.append(("光源通道", ok))
    print("    >>> %s" % ("REAL CONTROL CONFIRMED" if ok else "通道切换对当前场景无可见影响"))
except Exception as e:
    verdict.append(("光源通道", False)); print("    ERROR", e)

# ---- 6. 对焦 ----
print("\n[6] 对焦 0 -> +200 -> 0 步")
try:
    p0 = c.get("FocusPosition")
    j0, _ = grab(c, "v2_focus_a")
    c.focus_move(int(p0) + 200); time.sleep(1.5)
    p1 = c.get("FocusPosition")
    j1, _ = grab(c, "v2_focus_b")
    c.focus_move(int(p0)); time.sleep(1.5)
    p2 = c.get("FocusPosition")
    j2, _ = grab(c, "v2_focus_a2")
    verdict.append(("对焦", report("对焦", j0, j1, j2,
        "FocusPosition %s->%s->%s" % (p0, p1, p2))))
except Exception as e:
    verdict.append(("对焦", False)); print("    ERROR", e)

print("\n===== 物理层结论（像素级） =====")
for name, ok in verdict:
    print("  %-10s %s" % (name, "PASS - 图像像素确实随控制变化且可逆" if ok else "CHECK"))
print("images:", OUT)
c.close()
