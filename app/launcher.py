# -*- coding: utf-8 -*-
"""启动器入口：解析包内路径 → 拉起内嵌 python 跑 GUI。

PyInstaller 打包成「微信导出助手.exe」，放到 便携版\ 根目录即可。
包内不写任何密钥/聊天数据；密钥在运行现场从本机微信进程提取。
"""
import os
import subprocess
import sys


def main():
    exe_dir = os.path.dirname(os.path.abspath(sys.argv[0]))
    py = os.path.join(exe_dir, "runtime", "python", "python.exe")
    gui = os.path.join(exe_dir, "app", "gui.py")
    if not os.path.exists(py) or not os.path.exists(gui):
        # 允许把 exe 放在包根的上一级或当前目录
        for base in (os.getcwd(), exe_dir):
            p = os.path.join(base, "runtime", "python", "python.exe")
            g = os.path.join(base, "app", "gui.py")
            if os.path.exists(p) and os.path.exists(g):
                py, gui = p, g
                break
        else:
            import tkinter.messagebox as mb
            mb.showerror("文件缺失", "未找到 runtime\\python 或 app\\gui.py。\n请把本程序放在「便携版」文件夹内运行，且不要单独移动它。")
            return 1
    env = dict(os.environ, PYTHONUTF8="1")
    proc = subprocess.Popen([py, gui], cwd=os.path.dirname(gui), env=env,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return proc.wait()


if __name__ == "__main__":
    sys.exit(main())
