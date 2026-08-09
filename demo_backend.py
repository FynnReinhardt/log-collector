# -*- coding: utf-8 -*-
"""
demo_backend.py — 模拟 T8 式「隐形后端进程」
本脚本由 t8style_log_ui.py 以 CREATE_NO_WINDOW 启动，本身不弹任何窗口，
只往 stdout 吐日志，由宿主 UI 用管道接走显示。
"""
import sys
import time
import random

def emit(line):
    print(line, flush=True)

def main():
    emit("[INFO] 后端已启动 (pid=%d), 监听 127.0.0.1:10422" % __import__("os").getpid())
    emit("[INFO] Python 3.13.13 · embedded runtime")
    emit("[INFO] 加载模型: models/v4.5B/checkpoints/realvis_xl.safetensors")
    time.sleep(0.6)

    stages = [
        ("[INFO] 加载 LoRA: korean-doll-likeness (rank=32)", 2.2),
        ("[WARN] LoRA 触发词缺失, 使用默认 trigger 词", 0.3),
        ("[INFO] 准备 VAE: vae-ft-mse-840000", 0.8),
        ("[INFO] 采样器: Euler a · 步数 28 · CFG 7.0", 0.4),
        ("[INFO] 任务队列: 3 个待处理", 0.5),
    ]
    for text, delay in stages:
        emit(text)
        time.sleep(delay)

    for job in range(1, 4):
        emit("[INFO] ===== 开始任务 #%d ===== (图生图 · 1024x1024)" % job)
        total = 100
        for pct in range(0, total + 1, 4):
            bar = "#" * (pct // 4) + "-" * (25 - pct // 4)
            extra = random.choice([
                "采样中 ...",
                "去噪 step %d/28" % (pct // 4),
                "refine ...",
                "细节增强 ...",
            ])
            emit("\r[INFO] 生成中 [%s] %3d%%  %s" % (bar, pct, extra))
            time.sleep(0.05)
        seed = random.randint(10**12, 10**13 - 1)
        emit("[INFO] 任务 #%d 完成 · seed=%d · 耗时 %.1fs" % (job, seed, 1.4 + job * 0.7))
        if job == 2:
            emit("[ERR ] 任务 #2 输出目录写入超时, 重试 1 次 ...")
            time.sleep(0.4)
            emit("[INFO] 重试成功, 已写入 output/task_%d.png" % job)

    emit("[INFO] 全部任务完成, 保持运行等待新请求 ...")
    # 保持进程存活, 模拟常驻服务; 宿主关窗时会 taskkill 掉我们
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        emit("[INFO] 收到退出信号, 正在清理 ...")

if __name__ == "__main__":
    main()
