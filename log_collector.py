# -*- coding: utf-8 -*-
"""
log_collector.py — Electron-style 日志收集器 (tkinter 自绘窗口)

借鉴 Electron 应用常见的「宿主 UI + 后端进程」架构:
  * 后端进程独立运行, 支持两种模式:
      - 默认      : CREATE_NEW_CONSOLE  → 后端有自己可见的 console 窗口
      - --hidden  : CREATE_NO_WINDOW    → 后端完全隐形, 无任何窗口
  * 日志窗口只负责收集日志 (stdout 管道回传 + 彩色渲染)
  * 顶部状态灯 = 按钮: 点击 = 重启后端进程
      - 绿 ● 运行中  红 ● 已停止  黄 ● 重启中
  * Job Object (KILL_ON_JOB_CLOSE) 防护: UI 无论以何种方式死亡, 后端不留孤儿
  * 关窗: 确认后 taskkill 后端 + 退出

用法:
  python log_collector.py            # 后端可见 (CREATE_NEW_CONSOLE)
  python log_collector.py --hidden   # 后端隐形 (CREATE_NO_WINDOW)
"""
import os
import sys
import queue
import threading
import subprocess
import argparse
import ctypes
from ctypes import wintypes

import tkinter as tk
from tkinter import ttk, messagebox

CREATE_NEW_CONSOLE = 0x00000010  # 后端开独立可见 console 窗口 (默认)
CREATE_NO_WINDOW   = 0x08000000  # 后端隐形, 不创建任何窗口 (--hidden)

# ---------- Windows Job Object 防护 ----------
# 把后端进程放进 Job, 设置 KILL_ON_JOB_CLOSE:
# 持有 Job 句柄的进程(UI)无论以何种方式死亡(含强杀/崩溃),
# Windows 都会自动终止 Job 内的所有进程 → 不会留孤儿。
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
JobObjectExtendedLimitInformation = 9


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def create_kill_on_close_job():
    """创建 Job 并设置 KILL_ON_JOB_CLOSE, 返回句柄 (int) 或 None"""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h_job = k32.CreateJobObjectW(None, None)
        if not h_job:
            return None
        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = k32.SetInformationJobObject(
            h_job, JobObjectExtendedLimitInformation,
            ctypes.byref(info), ctypes.sizeof(info))
        if not ok:
            return None
        return h_job
    except Exception:
        return None


def assign_to_job(h_job, process_handle):
    """把已启动的进程塞进 Job; 成功返回 True"""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        return bool(k32.AssignProcessToJobObject(h_job, process_handle))
    except Exception:
        return False


# ---------- 简单 ToolTip ----------
class ToolTip:
    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tip = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    def _show(self, _e):
        if self.tip:
            return
        x, y, _, _ = self.widget.bbox("insert") if self.widget.cget("text") else (0, 0, 0, 0)
        x = self.widget.winfo_rootx() + x + 16
        y = self.widget.winfo_rooty() + y + 20
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, bg="#11111b", fg="#cdd6f4",
                 font=("Segoe UI", 9), padx=8, pady=4,
                 relief="solid", bd=1).pack()

    def _hide(self, _e):
        if self.tip:
            self.tip.destroy()
            self.tip = None


# ---------- 日志窗口 ----------
BG      = "#1e1e2e"
BG_TOOL = "#313244"
FG      = "#cdd6f4"
ACCENT  = "#89b4fa"
GREEN   = "#a6e3a1"
YELLOW  = "#f9e2af"
RED     = "#f38ba8"
GRAY    = "#6c7086"
FONT    = ("Cascadia Code", 11)

MAX_LINES = 5000


class LogWindow:
    def __init__(self, root, hidden=False):
        self.root = root
        self.hidden = hidden
        self.proc = None
        self.h_job = None
        self.queue = queue.Queue()
        self.pending = []
        self.line_count = 0
        self.alive = False
        self.pulse_on = False

        title = "日志收集器 (后端隐形)" if hidden else "日志收集器 (后端窗口可见)"
        root.title(title)
        root.configure(bg=BG)
        root.geometry("820x520")
        root.minsize(560, 320)

        self._build_ui()
        self._start_backend()
        self._poll()
        self._pulse()
        root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- UI ----------
    def _build_ui(self):
        toolbar = tk.Frame(self.root, bg=BG_TOOL, padx=12, pady=8)
        toolbar.pack(fill="x")

        # 状态灯 = 按钮: 点击重启后端
        self.lamp = tk.Button(toolbar, text="●", width=3,
                              fg=RED, bg=BG_TOOL, relief="flat", bd=0,
                              activeforeground=GREEN, activebackground=BG_TOOL,
                              font=("Segoe UI", 14), cursor="hand2",
                              takefocus=False, command=self._restart_backend)
        self.lamp.pack(side="left")
        ToolTip(self.lamp, "点击: 重启后端进程\n绿=运行中  红=已停止  黄=重启中")

        tk.Label(toolbar, text="日志收集器", fg=ACCENT,
                 bg=BG_TOOL, font=("Segoe UI", 11, "bold")).pack(side="left", padx=(8, 0))

        tk.Button(toolbar, text="清空日志", command=self._clear,
                  bg="#45475a", fg=FG, activebackground="#585b70",
                  activeforeground=FG, relief="flat", padx=12, pady=2,
                  font=("Segoe UI", 9)).pack(side="right")

        # 日志区
        wrap = tk.Frame(self.root, bg=BG)
        wrap.pack(fill="both", expand=True, padx=12, pady=(10, 4))
        self.text = tk.Text(wrap, bg=BG, fg=FG, font=FONT, wrap="word",
                            bd=0, highlightthickness=0, padx=10, pady=8,
                            state="disabled", cursor="arrow")
        sb = ttk.Scrollbar(wrap, command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)

        self.text.tag_configure("INFO", foreground=FG)
        self.text.tag_configure("WARN", foreground=YELLOW)
        self.text.tag_configure("ERR",  foreground=RED)
        self.text.tag_configure("DIM",  foreground=GRAY)

        self.status = tk.Label(self.root, text="后端: 启动中 ...",
                               bg=BG, fg=GRAY, anchor="w",
                               font=("Segoe UI", 9), padx=12)
        self.status.pack(fill="x", pady=(0, 8))

    def _append(self, line):
        self.text.configure(state="normal")
        if line.startswith("\r"):
            end = self.text.index("end-1c")
            start = self.text.index("end-1c linestart")
            self.text.delete(start, end)
            line = line[1:]
        tag = "INFO"
        if line.startswith("[WARN"): tag = "WARN"
        elif line.startswith("[ERR"): tag = "ERR"
        elif line.startswith("\t"):   tag = "DIM"
        self.text.insert("end", line + "\n", (tag,))
        self.text.configure(state="disabled")
        self.text.see("end")
        self.line_count += 1
        if self.line_count > MAX_LINES:
            self.text.configure(state="normal")
            self.text.delete("1.0", "2.0")
            self.text.configure(state="disabled")
            self.line_count -= 1

    def _clear(self):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")
        self.line_count = 0

    # ---------- 后端进程管理 ----------
    def _start_backend(self):
        here = os.path.dirname(os.path.abspath(__file__))
        backend = os.path.join(here, "demo_backend.py")
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"

        flags = CREATE_NO_WINDOW if self.hidden else CREATE_NEW_CONSOLE
        self.h_job = create_kill_on_close_job()
        job_ok = False
        try:
            self.proc = subprocess.Popen(
                [sys.executable, "-u", backend],
                cwd=here,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                creationflags=flags,   # ← 可见 或 隐形, 由 --hidden 决定
            )
            if self.h_job:
                job_ok = assign_to_job(self.h_job, self.proc._handle)
        except Exception as e:
            self._append(f"[ERR ] 启动后端失败: {e}")
            self.status.configure(text=f"后端启动失败: {e}", fg=RED)
            return

        self.alive = True
        self._set_lamp(GREEN)
        mode_tag = "隐形运行 (CREATE_NO_WINDOW)" if self.hidden else "可见窗口 (CREATE_NEW_CONSOLE)"
        job_tag = "Job对象防护已启用" if job_ok else "Job对象不可用(仅taskkill兜底)"
        self.status.configure(
            text=f"后端 pid={self.proc.pid} · {mode_tag} · {job_tag} · 点击●重启",
            fg=GRAY)
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()

    def _restart_backend(self):
        """状态灯按钮: 重启后端进程"""
        if self.proc is not None and self.proc.poll() is None:
            self._set_lamp(YELLOW)
            self.status.configure(text=f"正在重启后端 (旧 pid={self.proc.pid}) ...", fg=YELLOW)
            self._append(f"[INFO] 收到重启请求, 终止旧后端 pid={self.proc.pid}")
            self._kill_backend(self.proc)
            self.root.after(400, self._start_backend)
        else:
            self._set_lamp(YELLOW)
            self.status.configure(text="正在启动后端 ...", fg=YELLOW)
            self._start_backend()

    def _kill_backend(self, proc=None):
        proc = proc or self.proc
        if proc and proc.poll() is None:
            if os.name == "nt":
                # taskkill 自己不开窗 (CREATE_NO_WINDOW)
                subprocess.Popen(
                    ["taskkill", "/pid", str(proc.pid), "/f", "/t"],
                    creationflags=0x08000000)
            else:
                proc.terminate()

    def _reader(self, proc):
        """子进程输出 → queue (阻塞读, 不卡 UI); EOF 时带回 proc 引用"""
        assert proc.stdout
        for raw in proc.stdout:
            try:
                line = raw.decode("utf-8", errors="replace").rstrip("\n")
            except Exception:
                line = str(raw)
            self.queue.put(("line", proc, line))
        self.queue.put(("eof", proc, None))

    def _poll(self):
        try:
            while True:
                kind, proc, payload = self.queue.get_nowait()
                if kind == "eof":
                    # 只有「当前进程」退出才算停止(重启时的旧进程 EOF 要忽略)
                    if proc is self.proc:
                        self._on_backend_exit()
                else:
                    self.pending.append(payload)
        except queue.Empty:
            pass
        if self.pending:
            for line in self.pending:
                self._append(line)
            self.pending.clear()
        if self.alive:
            self.root.after(50, self._poll)

    def _on_backend_exit(self):
        self.alive = False
        self._set_lamp(RED)
        self._append("[ERR ] 后端进程已退出 (点击 ● 可重启)")
        self.status.configure(text="后端已停止 · 点击 ● 重启", fg=RED)

    def _set_lamp(self, color):
        self.lamp.configure(fg=color)

    def _pulse(self):
        if not self.alive:
            return
        self.pulse_on = not self.pulse_on
        self.lamp.configure(fg=GREEN if self.pulse_on else BG_TOOL)
        self.root.after(700, self._pulse)

    # ---------- 关闭 ----------
    def _on_close(self):
        if messagebox.askokcancel(
                "确认退出",
                "确定要退出吗？\n\n后端进程会被终止 (taskkill /f /t)。",
                icon="warning"):
            self._kill_backend()
            self.root.destroy()


def main():
    parser = argparse.ArgumentParser(
        description="Electron-style 日志收集器 (tkinter)")
    parser.add_argument("--hidden", action="store_true",
                        help="后端进程隐形启动 (CREATE_NO_WINDOW); 默认可见")
    args = parser.parse_args()

    root = tk.Tk()
    LogWindow(root, hidden=args.hidden)
    root.mainloop()


if __name__ == "__main__":
    main()
