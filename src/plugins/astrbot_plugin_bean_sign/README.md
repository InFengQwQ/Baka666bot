# astrbot_plugin_bean_sign

AstrBot 插件：在 QQ 聊天里发送一条参数，生成“黄豆举牌”递归 Lottie 动图，并直接回传 GIF。

![预览](./preview.png)

## 功能

- 聊天命令：`/黄豆 10101010` 或 `/bean 10101010`，机器人直接回复 GIF
- 支持任意 `1 / 0 / x / y` 序列，长度 1~8 位（外层 → 内层）
- 支持同款递归、交错递归、交换牌子等组合
- 首次生成会启动本机无头 Edge 渲染（约 10~15 秒），之后相同序列命中缓存
- 生成全部在本地完成，**不调用任何在线生图 API**
- 不会改动 QQbot / NapCat；插件只作为 AstrBot 的插件加载

## 参数规则

| 参数 | 含义 |
|---|---|
| `1` | 对的对的（笑脸 + 绿勾） |
| `0` | 不对不对（哭脸 + 红叉） |
| `x` | 笑脸举不对（笑脸 + 红叉） |
| `y` | 哭脸举对（哭脸 + 绿勾） |

从左到右表示**外层到内层**：

- `1` → 对的对的
- `0` → 不对不对
- `x` → 笑脸举不对
- `y` → 哭脸举对
- `11111111` → 同款递归 · 笑脸
- `00000000` → 同款递归 · 哭脸
- `10101010` → 交错递归 · 笑脸
- `01010101` → 交错递归 · 哭脸

QQ 里默认命令前缀为 `/`，如果你的 AstrBot 修改了前缀，按你的前缀使用。

别名：`/黄豆举牌 10101010`、`/bean 10101010`

不带参数或参数为 `help` / `帮助` 时会回复用法。

## 依赖与安装

### 1. 放入插件目录

把本目录放到 AstrBot 的插件目录，例如：

```text
<AstrBot 数据目录>/data/plugins/astrbot_plugin_bean_sign/
```

目录名保留 `astrbot_plugin_bean_sign`。

### 2. 安装 Python 依赖

需要 **Playwright**。AstrBot 的插件管理可能已自动安装；如果没有，请用 AstrBot 实际使用的 Python 环境执行：

```bash
python -m pip install -r requirements.txt
```

如果用的是 AstrBot Launcher，Python 通常是安装目录下的
`instance/venv/Scripts/python.exe`（Windows）或 `instance/venv/bin/python`（Linux/macOS）。

### 3. 浏览器

插件会按顺序尝试：

1. 本机 Microsoft Edge（`msedge`）
2. 本机 Google Chrome（`chrome`）
3. Playwright 自带的 Chromium

Windows 上一般已经安装了 Edge，不需要额外下载浏览器。
如果两者都没有，可以执行：

```bash
python -m playwright install chromium
```

### 4. 加载插件

在 AstrBot 的 WebUI / 插件管理中启用或重载本插件。是否需要重启 AstrBot 取决于你的 AstrBot 版本；不需要重启 QQbot / NapCat。

首次执行 `/黄豆 10101010` 会花约 10~15 秒生成；之后相同参数会直接使用缓存。

## 工作原理

```text
/黄豆 10101010
        ↓
AstrBot 插件
        ↓  启动本地临时 HTTP 服务（随机端口，仅 127.0.0.1）
Playwright 启动无头 Edge
        ↓  打开随插件附带的 Lottie 生成器页面
        ↓  点击“导出 GIF”，等待浏览器下载
写入插件数据目录缓存
        ↓
event.image_result(path)
        ↓
QQ 直接发送 GIF
```

- 网页资源放在 `web/`，是独立网页版生成器的内置副本。
- **不需要联网**；生成时只会访问本机的临时 HTTP 服务。
- 缓存目录：`data/plugin_data/astrbot_plugin_bean_sign/gif_cache_v1/`
- 缓存最多保留 16 个 GIF，超出后按最近使用时间清理。
- 生成使用全局串行锁，避免多个命令同时启动多个无头浏览器。

## 输出规格

- 50fps、100 帧、20ms/帧、2 秒循环
- 透明背景
- 单层参数：512×512
- 递归参数：512×426
- 文件约 2.5MB

## 文件结构

```text
.
├── main.py                    # AstrBot 插件入口 / 命令处理 / 缓存
├── renderer.py                # 本地 HTTP 服务 + Playwright 无头渲染
├── metadata.yaml
├── requirements.txt
├── preview.png
├── THIRD_PARTY_LICENSES.md
└── web/                       # 生成器页面与素材（独立网页版副本）
    ├── index.html
    ├── js/
    ├── data/
    └── images/
```

## 常见问题

**提示“缺少 Playwright 依赖”**

用 AstrBot 的 Python 环境安装：

```bash
python -m pip install -r requirements.txt
```

**提示无法启动无头浏览器**

安装 Microsoft Edge 或 Google Chrome；或者执行：

```bash
python -m playwright install chromium
```

**生成很慢或超时**

首次生成需要无头浏览器启动和 100 帧渲染，约 10~15 秒；同一参数第二次会走缓存。
如果机器负载很高，可能更慢。

**QQ 里只显示静态图 / 不动**

先确认发送的是 GIF 文件本身；不同 QQ 客户端对动图表情的展示有差异。直接查看 `event.image_result` 的发送结果最稳妥。

## 第三方依赖

- [lottie-web](https://github.com/airbnb/lottie-web)（MIT）
- [gifenc](https://github.com/mattdesl/gifenc)（MIT）
- [Playwright](https://github.com/microsoft/playwright)（Apache-2.0）

完整第三方许可见 [THIRD_PARTY_LICENSES.md](./THIRD_PARTY_LICENSES.md)。
