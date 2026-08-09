# Electron-style Log Collector

> 借鉴 Electron 应用「宿主 UI + 后端进程」架构的 **tkinter 自绘日志收集器** demo。
> A tkinter log-collector demo that mimics the host-UI + backend-process architecture common in Electron apps.

深色主题（Catppuccin 风）的日志窗口 + 独立后端进程，后端支持**可见 / 隐形**两种模式；顶部的**状态灯本身就是重启按钮**；通过 Windows **Job Object** 保证 UI 无论怎么死，后端都不会留孤儿进程。

---

## 特性

- 🖥️ **后端进程两种模式**
  - 默认：`CREATE_NEW_CONSOLE` —— 后端有自己独立的可见 console 窗口
  - `--hidden`：`CREATE_NO_WINDOW` —— 后端完全隐形，不弹任何窗口
- 📜 **日志窗口只负责收集日志**：stdout 管道回传 + 彩色渲染（INFO 白 / WARN 黄 / ERR 红）+ `\r` 进度行原地刷新
- 🟢 **状态灯 = 按钮**：点击即重启后端；绿=运行中（呼吸）、红=已停止、黄=重启中；悬停有提示气泡
- 🛡️ **Job Object 防护**（`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`，纯 ctypes）：UI 进程无论正常关闭、任务管理器强杀还是崩溃，Windows 内核都会自动终止 Job 内的全部后端进程，**绝不产生孤儿进程**
- ❌ **关窗确认**：关闭日志窗口前弹确认框，确认后 `taskkill /f /t` 终止后端再退出
- 🔁 **进程感知**：后端被外部关闭（如手动关掉它的 console 窗口）→ 管道 EOF → 状态灯自动变红，点灯即可重新拉起
- 🧵 无第三方依赖（仅标准库：tkinter / subprocess / ctypes / queue / threading）

## 架构

```
┌─────────────────────┐    stdout/stderr     ┌──────────────────────┐
│  日志收集窗口 (UI)    │ ◄──── 管道回传 ─────── │  后端进程 (独立)       │
│  tkinter 自绘窗口     │                      │  demo_backend.py      │
│  · 彩色日志渲染        │                      │  · 可见 (默认)          │
│  · 状态灯=重启按钮     │                      │  · 隐形 (--hidden)     │
│  · Job 句柄持有者      │ ──── taskkill ────► │  · Job 内成员          │
└─────────────────────┘                      └──────────────────────┘
        │  UI 死亡(任何方式) → Job 关闭 → 后端自动终止 (不留孤儿)
```

- `log_collector.py` —— 宿主日志窗口（UI），管理后端生命周期
- `demo_backend.py` —— 模拟后端：输出带时间戳的任务日志（加载模型、图像生成、进度条、错误重试），跑完后保持常驻

## 快速开始

需要 Python 3.7+（tkinter 内置，无需额外安装）。

```bash
# 后端可见（默认）：会额外弹出一个后端的 console 窗口
python log_collector.py

# 后端隐形：后端完全无窗口，日志只出现在收集器里
python log_collector.py --hidden
```

### 交互

| 操作 | 效果 |
|---|---|
| 点击状态灯 ● | 后端运行中 → 先停再启；已停止 → 直接启动 |
| 手动关掉后端 console 窗口 | 状态灯变红，点灯可重新拉起 |
| 清空日志 | 清空收集器显示 |
| 关闭日志窗口 | 弹确认 → 终止后端 → 退出 |

## 原理摘要

1. **后端进程**用 `subprocess.Popen` 启动，`creationflags` 决定可见性：
   - `CREATE_NEW_CONSOLE` (0x10)：新建独立控制台窗口
   - `CREATE_NO_WINDOW` (0x08000000)：完全隐形
2. **日志收集**：`stdout=PIPE, stderr=STDOUT`，reader 线程阻塞读管道 → `queue.Queue` → tkinter 每 50ms 批量刷新 Text（不卡 UI）。
3. **Job Object 防孤儿**：`CreateJobObjectW` + `SetInformationJobObject(KILL_ON_JOB_CLOSE)` + `AssignProcessToJobObject`，纯 `ctypes` 实现，是 Electron 管理子进程的标准机制。UI 死亡 → Job 句柄关闭 → 内核自动终止 Job 内所有进程。
4. **重启判定**：reader 线程 EOF 时带回 `proc` 引用，只有「当前进程」的 EOF 才置红，重启时的旧进程 EOF 会被忽略，避免状态错乱。

## 打包成 exe（可选）

```bash
pip install pyinstaller
pyinstaller -F -w log_collector.py          # 后端可见版
pyinstaller -F -w --name log-collector-hidden log_collector.py -- --hidden  # 隐形版(需带参数)
```

> 注意：`-w` 会隐藏控制台窗口，因此打包后建议配合 `--hidden` 使用隐形模式；可见模式下后端窗口由 `CREATE_NEW_CONSOLE` 自行创建，不受宿主 `-w` 影响。

## 文件结构

```
electron-style-log-collector/
├── log_collector.py    # 宿主日志窗口 (UI)
├── demo_backend.py     # 模拟后端进程
└── README.md
```

## License

MIT
