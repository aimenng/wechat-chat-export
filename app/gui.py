# -*- coding: utf-8 -*-
"""便携版 GUI：选联系人 → 勾选导出选项 → 跑 export_chat → 打开输出目录。

运行方式：由启动器用内嵌 python 拉起（sys.path 已含 app/）。
本文件不做任何密钥硬编码；密钥在运行现场从本机微信进程提取。
"""
import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

APP_DIR = os.path.dirname(os.path.abspath(__file__))
PKG_ROOT = os.path.dirname(APP_DIR)  # 便携版\
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from wechatauto.db import (  # noqa: E402
    WeChatDB, auto_detect_db_dir, auto_detect_db_dir_with_source, list_accounts,
)

EMB_PY = os.path.join(PKG_ROOT, "runtime", "python", "python.exe")
OUT_ROOT = os.path.join(PKG_ROOT, "导出")
KEYS_DIR = os.path.join(PKG_ROOT, "keys")


def pick_account_dir(root: str) -> str:
    """含 db_storage 的账号目录，多账号取最近活跃。"""
    if not os.path.isdir(root):
        raise RuntimeError(f"微信数据目录不存在：{root}")
    direct = os.path.join(root, "db_storage")
    if os.path.isdir(direct):
        return os.path.basename(root)
    cands = []
    for name in os.listdir(root):
        p = os.path.join(root, name)
        if os.path.isdir(p) and os.path.isdir(os.path.join(p, "db_storage")):
            latest = 0.0
            for dp, _, fs in os.walk(os.path.join(p, "db_storage")):
                for f in fs:
                    if f.endswith(".db"):
                        try:
                            latest = max(latest, os.path.getmtime(os.path.join(dp, f)))
                        except OSError:
                            pass
            cands.append((latest, name))
    if not cands:
        raise RuntimeError("未找到含 db_storage 的微信账号目录")
    return sorted(cands, reverse=True)[0][1]


def human_size(n: int) -> str:
    f = float(n)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if f < 1024 or u == "TB":
            return f"{f:.0f} {u}" if u == "B" else f"{f:.1f} {u}"
        f /= 1024
    return f"{n} B"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("微信聊天记录导出 · 便携版")
        self.geometry("860x680")
        self.minsize(760, 600)
        self.db = None
        self.contacts = []          # [(display, username)]
        self.filtered = []
        self.log_q = queue.Queue()
        self.worker = None
        self.proc = None
        self._build()

    # ---------- UI ----------
    def _build(self):
        pad = {"padx": 10, "pady": 4}
        top = ttk.Frame(self)
        top.pack(fill="x", **pad)
        ttk.Label(top, text="微信数据目录：").pack(side="left")
        detected, self.detect_source = auto_detect_db_dir_with_source()
        self.dir_var = tk.StringVar(value=detected or "")
        ttk.Entry(top, textvariable=self.dir_var, width=52).pack(side="left", fill="x", expand=True)
        ttk.Button(top, text="浏览…", command=self._browse).pack(side="left", padx=4)
        ttk.Button(top, text="重新检测", command=self._redetect).pack(side="left", padx=4)
        ttk.Button(top, text="读取联系人", command=self.load_contacts).pack(side="left", padx=4)
        self.source_var = tk.StringVar(value=(
            f"检测来源：{self.detect_source}" if detected else
            "未自动找到：请按微信「设置 → 账号与存储 → 存储位置」选择同一目录"
        ))
        ttk.Label(self, textvariable=self.source_var, foreground="#667").pack(anchor="w", padx=10)

        mid = ttk.Frame(self)
        mid.pack(fill="both", expand=True, **pad)
        left = ttk.Frame(mid)
        left.pack(side="left", fill="both", expand=True)
        sf = ttk.Frame(left)
        sf.pack(fill="x")
        ttk.Label(sf, text="搜索联系人：").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._apply_filter())
        ttk.Entry(sf, textvariable=self.search_var).pack(side="left", fill="x", expand=True)
        self.listbox = tk.Listbox(left, height=16, activestyle="dotbox", exportselection=False)
        self.listbox.pack(fill="both", expand=True, pady=4)
        self.listbox.bind("<<ListboxSelect>>", self._on_pick)
        self.listbox.bind("<Double-Button-1>", lambda e: self._on_pick())

        right = ttk.LabelFrame(mid, text="导出选项")
        right.pack(side="left", fill="y", padx=(10, 0))
        self.opt_media = tk.BooleanVar(value=True)
        self.opt_incr = tk.BooleanVar(value=True)
        self.opt_anon = tk.BooleanVar(value=False)
        self.opt_burn = tk.BooleanVar(value=False)
        self.opt_embed = tk.BooleanVar(value=False)
        self.opt_epub = tk.BooleanVar(value=True)
        self.opt_epub_embed = tk.BooleanVar(value=False)
        self.opt_ocr = tk.BooleanVar(value=False)
        self.opt_transcribe = tk.BooleanVar(value=False)
        self.opt_ics = tk.BooleanVar(value=True)
        self.opt_report = tk.BooleanVar(value=True)
        self.opt_nav = tk.BooleanVar(value=True)
        opts = [
            (self.opt_media, "导出媒体（图片/语音/视频/文件/表情）"),
            (self.opt_incr, "增量导出（只追加新消息）"),
            (self.opt_anon, "脱敏（人名代号化 + PII 模糊化）"),
            (self.opt_burn, "销毁脱敏映射表"),
            (self.opt_embed, "媒体内嵌进 HTML（单文件分享）"),
            (self.opt_epub, "生成 EPUB 电子书（轻量链接版）"),
            (self.opt_epub_embed, "EPUB 内嵌媒体（体积大）"),
            (self.opt_ocr, "图片离线文字识别（Win10+）"),
            (self.opt_transcribe, "语音转写（需自备 whisper 模型）"),
            (self.opt_ics, "提取日历事件 .ics"),
            (self.opt_report, "生成统计报告"),
            (self.opt_nav, "生成导出目录导航页"),
        ]
        for var, text in opts:
            ttk.Checkbutton(right, text=text, variable=var).pack(anchor="w", padx=8, pady=2)

        self.pick_var = tk.StringVar(value="尚未选择联系人")
        ttk.Label(self, textvariable=self.pick_var, foreground="#2a6").pack(anchor="w", **pad)

        act = ttk.Frame(self)
        act.pack(fill="x", **pad)
        self.btn_export = ttk.Button(act, text="开始导出", command=self.start_export, state="disabled")
        self.btn_export.pack(side="left")
        ttk.Button(act, text="打开输出目录", command=self._open_out).pack(side="left", padx=6)
        ttk.Button(act, text="打开导航页", command=self._open_nav).pack(side="left")
        initial = "就绪：已自动定位数据目录" if detected else "请先选择微信数据目录"
        self.status_var = tk.StringVar(value=initial)
        ttk.Label(self, textvariable=self.status_var, foreground="#666").pack(anchor="w", padx=10)

        self.log = tk.Text(self, height=14, wrap="word", bg="#111", fg="#ddd",
                           font=("Consolas", 9))
        self.log.pack(fill="both", expand=True, padx=10, pady=(2, 10))
        self.log.configure(state="disabled")
        self.after(120, self._drain_log)
        self.selected = None
        # 双击即用：启动后自动读密钥 + 拉联系人
        self.after(400, self.load_contacts)

    # ---------- helpers ----------
    def _browse(self):
        initial = self.dir_var.get() or os.environ.get("USERPROFILE") or "C:\\"
        d = filedialog.askdirectory(initialdir=initial)
        if d:
            self.dir_var.set(d)
            self.detect_source = "用户手动选择"
            self.source_var.set("检测来源：用户手动选择")

    def _redetect(self):
        self.status_var.set("正在重新检测微信数据目录…")
        self.update_idletasks()
        path, source = auto_detect_db_dir_with_source()
        if path:
            self.dir_var.set(path)
            self.detect_source = source
            self.source_var.set(f"检测来源：{source}")
            self.status_var.set("检测成功，可以读取联系人")
            self._say(f"[i] 自动检测：{path}\n[i] 来源：{source}")
        else:
            self.source_var.set("未自动找到：请按微信「设置 → 账号与存储 → 存储位置」选择同一目录")
            self.status_var.set("未自动找到，请手动选择数据目录")
            self._say("[!] 自动检测未找到；可按微信设置里的存储位置手动选择。")

    def _say(self, text: str):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _drain_log(self):
        try:
            while True:
                kind, payload = self.log_q.get_nowait()
                if kind == "log":
                    self._say(payload)
                elif kind == "status":
                    self.status_var.set(payload)
                elif kind == "contacts":
                    self.contacts = payload
                    self._apply_filter()
                    self.status_var.set(f"读取到 {len(self.contacts)} 个会话，搜索后点选联系人")
                elif kind == "picked":
                    self.pick_var.set(payload)
                    self.btn_export.configure(state="normal")
                elif kind == "done":
                    self.btn_export.configure(state="normal")
                    self.status_var.set(payload)
                elif kind == "error":
                    self.btn_export.configure(state="normal")
                    self.status_var.set("出错")
                    messagebox.showerror("出错了", payload)
        except queue.Empty:
            pass
        self.after(120, self._drain_log)

    # ---------- contacts ----------
    def load_contacts(self):
        self.status_var.set("正在读取密钥并解密联系人库…（首次约几秒）")
        self.btn_export.configure(state="disabled")
        threading.Thread(target=self._load_contacts_worker, daemon=True).start()

    def _load_contacts_worker(self):
        try:
            root = self.dir_var.get().strip()
            if not root:
                raise RuntimeError("请先自动检测或手动选择微信数据目录")
            acc = pick_account_dir(root)
            os.makedirs(KEYS_DIR, exist_ok=True)
            keys_file = os.path.join(KEYS_DIR, f"{acc}.json")
            self.log_q.put(("log", f"[i] 数据目录 {root} | 账号 {acc}"))
            if getattr(self, "detect_source", ""):
                self.log_q.put(("log", f"[i] 目录来源：{self.detect_source}"))
            db = WeChatDB(root, keys_file, None, acc)
            try:
                db._save_keys()
            except Exception:
                pass
            self.db = db
            sessions = db.get_sessions(limit=100000)
            try:
                nm = db.nickname_map()
            except Exception:
                nm = {}
            items = []
            for r in sessions:
                u = r.get("username") or ""
                if not u:
                    continue
                nick = r.get("nick_name") or nm.get(u) or ""
                remark = r.get("remark") or ""
                label = remark or nick or u
                kind = "群" if u.endswith("@chatroom") else ("公众号" if u.startswith("gh_") else "联系人")
                items.append((f"{label}  [{kind}]  {u}", u))
            items.sort(key=lambda x: x[0].lower())
            self.log_q.put(("contacts", items))
        except Exception as e:
            self.log_q.put(("error", f"读取联系人失败：{e}\n\n请确认：本机微信已登录且在运行；数据目录选择正确。"))

    def _apply_filter(self):
        kw = self.search_var.get().strip().lower()
        self.listbox.delete(0, "end")
        self.filtered = [c for c in self.contacts if not kw or kw in c[0].lower()]
        for disp, _ in self.filtered[:3000]:
            self.listbox.insert("end", disp)
        if len(self.filtered) > 3000:
            self.listbox.insert("end", f"… 共 {len(self.filtered)} 条，请缩小搜索范围")

    def _on_pick(self, *_):
        sel = self.listbox.curselection()
        if not sel or not self.filtered:
            return
        idx = sel[0]
        if idx >= len(self.filtered):
            return
        disp, username = self.filtered[idx]
        self.selected = (disp, username)
        self.log_q.put(("picked", f"已选择：{disp}"))

    # ---------- export ----------
    def start_export(self):
        if not getattr(self, "selected", None):
            messagebox.showinfo("提示", "请先在列表里点选一个联系人")
            return
        disp, username = self.selected
        label = re.split(r"\s+\[", disp)[0]
        args = [EMB_PY, os.path.join(APP_DIR, "export_chat.py"),
                "--target", username,
                "--wechat", self.dir_var.get().strip(),
                "--out", OUT_ROOT]
        if not self.opt_media.get():
            args.append("--no-media")
        if self.opt_incr.get():
            args.append("--incremental")
        if self.opt_anon.get():
            args.append("--anonymize")
        if self.opt_burn.get():
            args.append("--burn-map")
        if self.opt_embed.get():
            args.append("--embed-media")
        if self.opt_epub.get():
            args.append("--epub")
        if self.opt_epub_embed.get():
            args.append("--epub-embed")
        if self.opt_ocr.get():
            args.append("--ocr")
        if self.opt_transcribe.get():
            args.append("--transcribe")
        if self.opt_ics.get():
            args.append("--ics")
        if not self.opt_report.get():
            args.append("--no-report")
        if not self.opt_nav.get():
            args.append("--no-nav")
        self.btn_export.configure(state="disabled")
        self.status_var.set(f"正在导出 {label} …")
        self._say("=" * 60)
        self._say(f"[>] 开始导出 {label} ({username})")
        threading.Thread(target=self._export_worker, args=(args,), daemon=True).start()

    def _export_worker(self, args):
        try:
            env = dict(os.environ, PYTHONUTF8="1")
            self.proc = subprocess.Popen(
                args, cwd=APP_DIR, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            for line in self.proc.stdout:
                self.log_q.put(("log", line.rstrip("\n")))
            rc = self.proc.wait()
            self.proc = None
            self.log_q.put(("done", "导出完成 ✅" if rc == 0 else f"导出进程退出码 {rc}（详见日志）"))
        except Exception as e:
            self.log_q.put(("error", f"导出失败：{e}"))

    def _open_out(self):
        os.makedirs(OUT_ROOT, exist_ok=True)
        os.startfile(OUT_ROOT)

    def _open_nav(self):
        nav = os.path.join(OUT_ROOT, "index.html")
        if os.path.exists(nav):
            os.startfile(nav)
        else:
            messagebox.showinfo("提示", "导航页还没生成，先导出一次")


def main():
    # 隐藏后台控制台窗口（若由 python.exe 而非 pythonw.exe 拉起）
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)
    except Exception:
        pass
    App().mainloop()


if __name__ == "__main__":
    main()
