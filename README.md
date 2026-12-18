# hikvx500

海康 VX500 智能相机（`DT-SL-SC-5M12`）**纯 Python 控制库**。

完整逆向自 GVCP / GenICam 协议抓包，**不依赖任何厂商 SDK / DLL / OpenCV**，Windows / Linux / macOS 均可运行，只要能连到相机。目标：一台 Ubuntu 独立发现 + 取图 + 全参数控制。

## 安装

零第三方依赖，纯 Python，一条命令装好即可用。

```bash
pip install hikvx500-1.0.0-py3-none-any.whl   # 离线安装发行包（推荐）
pip install .                                  # 从源码目录安装
pip install -e .                               # 开发安装
pip install '.[opencv]'                        # 可选：numpy + opencv（用于 Frame.array）
```

`py3-none-any` 表示同一份 wheel 通用于 Windows / Linux / macOS / Python 3.7+，
不需要编译、不下载任何依赖。无网络时把 wheel 拷到目标机直接装：
`pip install --no-index hikvx500-1.0.0-py3-none-any.whl`。

装好后验证：

```bash
python -c "import hikvx500; print(hikvx500.__version__)"   # 1.0.0
hikvx500 discover                                          # 发现相机
```

## 凭据配置

本库**不内置任何设备用户名/口令**。登录凭据由你提供，二选一：

```bash
# 方式 A：环境变量（推荐，避免口令出现在代码/命令行历史里）
export HIKVX500_USER='<你的用户名>'      # 可选，默认 Admin
export HIKVX500_PASSWORD='<你的口令>'
```

```python
# 方式 B：构造时显式传入
cam = VX500Camera("<camera-ip>", user="<user>", password="<password>")
```

命令行工具同样支持 `--user` / `--password`，不传则读环境变量。两者都没有时 `open()` 会抛出 `VX500AuthError`，不会使用任何内置默认口令。

## 快速开始

```python
from hikvx500 import VX500Camera, discover

# 1) 发现相机
for dev in discover():
    print(dev)                # 型号 @IP [MAC]

# 2) 连接并控制（凭据从环境变量读取）
cam = VX500Camera()           # 自动发现第一台；或传相机 IP
cam.open()                    # 登录 + 下载/解析 GenICam

print(cam.width, cam.height)  # 2368 1760
print("曝光:", cam.get("ExposureTime"))

cam.set("ExposureTime", 10000)         # 设曝光
cam.set("ExposureAuto", 0)             # 关自动曝光
cam.execute("AcquisitionStart")        # 执行 Command 节点

# 3) 取图
frame = cam.grab()
frame.save("shot.jpg")
print(frame.width, "x", frame.height, len(frame.jpeg), "bytes")

cam.close()
```

命令行：

```bash
hikvx500 discover
hikvx500 info <camera-ip>
hikvx500 features <camera-ip> --type Enumeration
hikvx500 features <camera-ip> --name Exposure
hikvx500 grab <camera-ip> -c 3 -o shot
# 凭据：export HIKVX500_PASSWORD=... 或加 --password <pwd>
```

## API 概览

### 发现
- `discover(timeout=2.0) -> list[DeviceInfo]` — 广播 GVCP DISCOVERY
- `discover_one()` — 返回首台

### 相机
- `VX500Camera(host=None, port=3966, user=None, password=None, timeout=1.0, retries=3)`
  - `host=None` 自动发现；`user/password=None` 时从 `HIKVX500_USER` / `HIKVX500_PASSWORD` 读取
- `open() / close() / is_open`，支持 `with VX500Camera(...) as cam:`
- `login(user=None, password=None)` — MD5 认证（凭据缺省时同上）
- `info` — `DeviceInfo`

### 参数控制（官方 app 能控的都支持）
- `features(node_type=None) -> list[FeatureInfo]` — 列出全部可访问节点（曝光/增益/白平衡/触发/ROI/帧率/IO...）
- `feature_info(name) -> FeatureInfo` — 节点元信息（类型/地址/范围/枚举值）
- `get(name) -> Any` — 读节点（Integer/Float/Enum/Boolean 自动转换；Enum 返回符号名）
- `set(name, value) -> bool` — 写节点（Enum 可传符号名或整数）
- `execute(command_name)` — 执行 Command 节点
- Converter 节点（如 `Gain`）自动应用 GenICam 换算公式，读写用工程单位（dB / µs）

#### 四类常用控制（已逐项真机验证写入生效）

| 类别 | 节点 / 属性 | 说明 |
|------|-------------|------|
| 曝光 | `exposure_time` (`ExposureTime`, µs)、`exposure_auto` (`ExposureAuto`: off/once/continuous) | `set_exposure_auto(bool)` 兼容旧接口 |
| 增益 | `gain` (`Gain`, dB)、`gain_auto` (`GainMode`: off/once/continous) | 经 Converter ×100 自动换算 |
| 光源（瞄准灯） | `aiming_light` / `light` (`AimingLight`: off/noexposue_on/on)、`light_on(no_exposure)`、`light_off()` | 瞄准/补光灯整体 |
| 光源（多路，可单独控制） | `light_channels()`、`select_light(ch)` / `lighting_channel`、`light_on_channel(ch, duration)`、`lighting_enabled`、`lighting_duration`、`lighting_flash_delay`、`flash_mode` | **10 路独立光源**：up/down/left/right/left_up/left_down/right_up/right_down/mid/all |
| 对焦 | `focus_step` (`FocusStep`)、`focus_move(steps)` (`FocusPositive`)、`auto_focus()` (`AutoFocus`)、`focus_reset()` (`FocusDefaultPos`)、只读 `focus_position`/`focus_state` | `FocusPosition` 为只读反馈，手动对焦写 `FocusPositive` |

```python
cam.exposure_time = 12000       # 曝光 12ms
cam.exposure_auto = "off"       # 关自动曝光
cam.gain = 4.0                  # 增益 4dB
cam.light_on()                  # 开补光灯（瞄准灯整体）

# 多路光源：10 路可单独选通控制
cam.light_channels()            # ['up','down','left','right','left_up','left_down',
                                #  'right_up','right_down','mid','all']
cam.select_light('up')          # 单独选通上方光源
cam.light_on_channel('right', duration=1000)  # 选通右侧 + 时长 1000µs + 使能
cam.flash_mode = 'flash_long'   # 常亮模式（或 flash_strobe 频闪）
cam.select_light('all')         # 恢复全开

cam.focus_step = 80             # 对焦步长
cam.focus_move(500)             # 移动对焦
cam.auto_focus()                # 自动对焦一次
```

> 光源说明：`AimingLight` 是瞄准/补光灯整体开关；`LightingSelect` + `LightingEnable` 是**10 路独立光源**（上/下/左/右/四角/中/全部），可逐路选通、设置时长与频闪。两者是不同硬件通道。另有 8 路 IO 输出模块（`IoModuleOutputEnable_0`~`_7`）用于触发外部设备。

> 所有节点均可通过 `get(name)`/`set(name, value)` 访问（共 ~5000 个节点、1211 个顶层特性，其中 104 项经全量扫描确认"写入后原始寄存器字节真被写变"，涵盖全部核心成像控制）。只读节点（如 `FocusPosition`）写入会被拒绝；未加载的算法模块参数、只读状态寄存器写了也不会生效，属相机正常行为。
>
> 「控制是否真的生效」已做像素级验证：改曝光/增益/瞄准灯/对焦后取图比对，像素变化 23%~96% 且改回后 0.1% 内复原——回包无法伪造图像像素。验证脚本见 `examples/prove_real_control.py`，全量扫描见 `examples/scan_all_controls.py`。

### 原始访问（高级）
- `read_reg(addr) / write_reg(addr, value)` — 32 位寄存器
- `read_memory(addr, length) / write_memory(addr, data)` — 任意长度内存块

### 取图
- `grab(timeout=None, count=1) -> Frame` — 取一帧
- `grab_many(count, timeout=None, callback=None) -> list[Frame]`
- `grab_stream(duration, callback=None)` — 连续采集
- `Frame.jpeg`（JPEG 字节）、`Frame.width/height`、`Frame.save(path)`、`Frame.array`（需 opencv）

## 协议说明（逆向成果）

VX500 使用**私有封装的 GigE Vision 控制协议（GVCP）** + 标准 GenICam：

- 帧格式（大端）：请求 `42 01 | CMD(2) | LEN(2) | REQID(2) | PAYLOAD`，响应 `00 00 | ACK(2) | LEN(2) | REQID(2) | PAYLOAD`，`ACK = CMD|1`。
- 命令码：`0x80` READ_REG → `0x81`；`0x82` WRITE_REG → `0x83`；`0x84` READ_MEM（读 XML/寄存器，payload=地址+长度，响应含 4B 地址回显）→ `0x85`；`0x86` WRITE_MEM/私有命令（登录、写寄存器、AcquisitionStart）→ `0x87`（**写成功也可能回 `0x89`**）；`0x02` DISCOVERY → `0x03`。
  - 关键坑：写寄存器必须用 `0x86`，用 `0x84` 会被相机当成读取（ack 0x85 但寄存器不变）；`0x86` 的成功 ack 为 `0x87` 或 `0x89`。
- 登录（`0x86`）：用户名（16B 补齐）+ `MD5(password)` 的 ASCII hex（32B）。凭据由调用方提供，库内不内置任何口令。
- GenICam XML：登录后从相机 `0x100000` 分片读出 1.6MB zip（raw deflate），含全部控制节点定义。
- 取图：写寄存器 `0x50000=图像端口`、`0x50004=主机IP` → TCP 连 `9003` 发触发帧 → **相机反向 TCP 连回主机**推 JPEG（96B `$gMp` 头 + `ff d8 ff` JPEG，1760×2368 RGB8）。

详见源码 `protocol.py` 与项目工作日志。

## 依赖

仅 Python 标准库。`numpy` / `opencv-python` 为可选（`Frame.array` 用）。

## 免责声明

本项目为独立研究与互操作实现，与海康机器人（Hikrobot / HIKROBOT）**无任何关联、背书或授权**。"Hikrobot"、"VX500" 及相关型号名称为其各自所有者的商标。本项目仅供合法持有的设备在授权网络环境中使用；使用者应自行确保其使用行为符合当地法律法规及设备厂商条款。项目不内置任何设备凭据，登录口令须由使用者自行提供。

## License

MIT — 详见 [LICENSE](LICENSE)。
