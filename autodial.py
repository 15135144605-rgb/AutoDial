"""
AutoDial - 宽带自动重拨工具
Windows 系统托盘应用，监控宽带连接并自动重拨
"""

import sys
import os
import time
import threading
import subprocess
import winreg
import json
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path

# 第三方库：pystray, Pillow
try:
    import pystray
    from PIL import Image, ImageDraw
except ImportError:
    print("缺少依赖，请先运行: pip install pystray pillow")
    sys.exit(1)

# ── 配置文件 ──────────────────────────────────────────────────────────────────
CONFIG_PATH = Path(os.environ["APPDATA"]) / "AutoDial" / "config.json"
CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)

DEFAULT_CONFIG = {
    "connection_name": "宽带连接",   # Windows 宽带连接名称
    "username": "",                   # PPPoE 用户名（可为空，留给系统凭据）
    "password": "",                   # PPPoE 密码（可为空）
    "check_interval": 15,            # 检测间隔（秒）
    "auto_redial": True,             # 断线自动重拨
    "autostart": False,              # 开机自启动
}

def load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                cfg = json.load(f)
            # 补全缺失字段
            for k, v in DEFAULT_CONFIG.items():
                cfg.setdefault(k, v)
            return cfg
        except Exception:
            pass
    return dict(DEFAULT_CONFIG)

def save_config(cfg: dict):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)

# ── 注册表自启动 ──────────────────────────────────────────────────────────────
APP_NAME = "AutoDial"
EXE_PATH = sys.executable if getattr(sys, "frozen", False) else f'"{sys.executable}" "{os.path.abspath(__file__)}"'

def set_autostart(enable: bool):
    key = winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Run",
        0, winreg.KEY_SET_VALUE
    )
    if enable:
        winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, EXE_PATH)
    else:
        try:
            winreg.DeleteValue(key, APP_NAME)
        except FileNotFoundError:
            pass
    winreg.CloseKey(key)

def get_autostart() -> bool:
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0, winreg.KEY_READ
        )
        winreg.QueryValueEx(key, APP_NAME)
        winreg.CloseKey(key)
        return True
    except FileNotFoundError:
        return False

# ── 日志 ──────────────────────────────────────────────────────────────────────
LOG_PATH = Path(os.environ["APPDATA"]) / "AutoDial" / "autodial.log"

_LOG_READY = False
def _log(msg: str):
    global _LOG_READY
    if not _LOG_READY:
        try:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            _LOG_READY = True
        except Exception:
            return
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}\n"
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass

# ── 网络检测 & 拨号 ───────────────────────────────────────────────────────────
def _run(args: list, timeout: int = 5) -> subprocess.CompletedProcess:
    """执行命令，统一处理编码和窗口隐藏。"""
    return subprocess.run(
        args,
        capture_output=True, timeout=timeout,
        creationflags=subprocess.CREATE_NO_WINDOW
    )

def _decode(raw: bytes) -> str:
    """尝试多种编码解码命令输出。"""
    for enc in ["gbk", "gb2312", "utf-8"]:
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("gbk", errors="replace")

def is_internet_available() -> bool:
    """ping 公网 DNS，判断是否真正能上网。"""
    try:
        r = _run(["ping", "-n", "1", "-w", "2000", "114.114.114.114"], timeout=5)
        return r.returncode == 0
    except Exception:
        return False

def is_rasdial_connected(connection_name: str) -> bool:
    """用 rasdial <名称> 查询拨号状态（已连接 = True）。"""
    if not connection_name:
        return False
    try:
        r = _run(["rasdial", connection_name], timeout=8)
        raw = r.stdout + r.stderr
        # 返回码 0 一定在线
        if r.returncode == 0:
            return True
        # 返回码非 0 但输出里有"已连接"也算在线（兼容某些情况）
        text = _decode(raw)
        if "已连接" in text or "already connected" in text.lower():
            return True
        return False
    except Exception:
        return False

def do_dial(connection_name: str, username: str, password: str) -> bool:
    """调用 rasdial 拨号。成功返回 True。"""
    cmd = ["rasdial", connection_name]
    if username and password:
        cmd += [username, password]
    _log(f"DIAL: {' '.join(cmd if len(cmd) <= 2 else cmd[:2] + ['***'])}")
    try:
        result = _run(cmd, timeout=30)
        raw = result.stdout + result.stderr
        text = _decode(raw)
        _log(f"DIAL result: rc={result.returncode}, text={text.strip()[:120]}")

        # 返回码 0 = 成功
        if result.returncode == 0:
            return True

        # 623 = 已连接（不需要重拨）
        if result.returncode == 623:
            _log("DIAL: already connected (623)")
            return True

        # 输出里明确说已连接
        if "已连接" in text or "已经连接" in text or "already connected" in text.lower():
            return True

        # 输出里指示已断开则不算成功
        return False
    except Exception as e:
        _log(f"DIAL exception: {e}")
        return False

# ── 托盘图标生成 ──────────────────────────────────────────────────────────────
def make_icon(color: str) -> Image.Image:
    """生成一个小圆点图标：green=在线, red=断线, gray=监控已停"""
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # 外圆（白色描边）
    draw.ellipse([4, 4, size - 4, size - 4], fill=color, outline="white", width=4)
    # 内部文字"D"（简单标识）
    draw.text((20, 16), "D", fill="white")
    return img

# ── 设置窗口 ──────────────────────────────────────────────────────────────────
class SettingsWindow:
    def __init__(self, app: "AutoDialApp"):
        self.app = app
        self.win = None

    def open(self):
        if self.win and self.win.winfo_exists():
            self.win.lift()
            return
        self.win = tk.Tk()
        self.win.title("AutoDial 设置")
        self.win.resizable(False, False)
        self.win.configure(bg="#1e1e2e")
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self._build()
        self.win.mainloop()

    def _build(self):
        cfg = self.app.config
        pad = {"padx": 12, "pady": 6}
        label_style = {"bg": "#1e1e2e", "fg": "#cdd6f4", "font": ("微软雅黑", 10)}
        entry_style = {"bg": "#313244", "fg": "#cdd6f4", "insertbackground": "#cdd6f4",
                       "relief": "flat", "font": ("微软雅黑", 10)}
        frame_style = {"bg": "#1e1e2e"}

        win = self.win

        # 标题
        tk.Label(win, text="⚡ AutoDial 宽带自动重拨", bg="#1e1e2e",
                 fg="#89dceb", font=("微软雅黑", 13, "bold")).grid(
            row=0, column=0, columnspan=2, pady=(16, 8), padx=16)

        # 状态栏
        self.status_var = tk.StringVar(value=self._status_text())
        self.status_label = tk.Label(win, textvariable=self.status_var,
                                     bg="#313244", fg="#a6e3a1",
                                     font=("微软雅黑", 10), relief="flat", padx=8, pady=4)
        self.status_label.grid(row=1, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 8))

        # 连接名
        tk.Label(win, text="宽带连接名称：", **label_style).grid(row=2, column=0, sticky="w", **pad)
        self.v_conn = tk.StringVar(value=cfg["connection_name"])
        tk.Entry(win, textvariable=self.v_conn, width=24, **entry_style).grid(row=2, column=1, **pad)

        # 用户名
        tk.Label(win, text="用户名（可空）：", **label_style).grid(row=3, column=0, sticky="w", **pad)
        self.v_user = tk.StringVar(value=cfg["username"])
        tk.Entry(win, textvariable=self.v_user, width=24, **entry_style).grid(row=3, column=1, **pad)

        # 密码
        tk.Label(win, text="密码（可空）：", **label_style).grid(row=4, column=0, sticky="w", **pad)
        self.v_pass = tk.StringVar(value=cfg["password"])
        tk.Entry(win, textvariable=self.v_pass, show="●", width=24, **entry_style).grid(row=4, column=1, **pad)

        # 检测间隔
        tk.Label(win, text="检测间隔（秒）：", **label_style).grid(row=5, column=0, sticky="w", **pad)
        self.v_interval = tk.IntVar(value=cfg["check_interval"])
        tk.Spinbox(win, from_=5, to=300, textvariable=self.v_interval, width=6,
                   bg="#313244", fg="#cdd6f4", relief="flat",
                   font=("微软雅黑", 10), buttonbackground="#45475a").grid(row=5, column=1, sticky="w", **pad)

        # 分隔线
        ttk.Separator(win, orient="horizontal").grid(row=6, column=0, columnspan=2,
                                                      sticky="ew", padx=16, pady=8)

        # 自动重拨
        self.v_auto = tk.BooleanVar(value=cfg["auto_redial"])
        tk.Checkbutton(win, text="断线自动重拨", variable=self.v_auto,
                       bg="#1e1e2e", fg="#cdd6f4", selectcolor="#313244",
                       activebackground="#1e1e2e", activeforeground="#89dceb",
                       font=("微软雅黑", 10)).grid(row=7, column=0, columnspan=2, sticky="w", padx=16)

        # 开机自启动
        self.v_start = tk.BooleanVar(value=get_autostart())
        tk.Checkbutton(win, text="开机自动启动", variable=self.v_start,
                       bg="#1e1e2e", fg="#cdd6f4", selectcolor="#313244",
                       activebackground="#1e1e2e", activeforeground="#89dceb",
                       font=("微软雅黑", 10)).grid(row=8, column=0, columnspan=2, sticky="w", padx=16)

        # 按钮区
        btn_frame = tk.Frame(win, bg="#1e1e2e")
        btn_frame.grid(row=9, column=0, columnspan=2, pady=14)

        def btn(text, cmd, color):
            return tk.Button(btn_frame, text=text, command=cmd,
                             bg=color, fg="white", relief="flat",
                             font=("微软雅黑", 10, "bold"),
                             padx=14, pady=6,
                             activebackground=color, activeforeground="white",
                             cursor="hand2")

        btn("立即重拨", self._manual_dial, "#89b4fa").pack(side="left", padx=6)
        btn("保存", self._save, "#a6e3a1").pack(side="left", padx=6)
        btn("关闭", self.close, "#f38ba8").pack(side="left", padx=6)

        # 实时刷新状态
        self._refresh_status()

    def _status_text(self) -> str:
        state = self.app.state
        icons = {"online": "🟢", "offline": "🔴", "dialing": "🟡", "stopped": "⚫"}
        labels = {"online": "在线", "offline": "已断线", "dialing": "正在重拨…", "stopped": "监控已停止"}
        ico = icons.get(state, "⚪")
        lbl = labels.get(state, state)
        return f"{ico} 状态：{lbl}   |   连接名：{self.app.config['connection_name']}"

    def _refresh_status(self):
        if self.win and self.win.winfo_exists():
            txt = self._status_text()
            self.status_var.set(txt)
            color = {"online": "#a6e3a1", "offline": "#f38ba8",
                     "dialing": "#f9e2af", "stopped": "#6c7086"}.get(self.app.state, "#6c7086")
            self.status_label.config(fg=color)
            self.win.after(2000, self._refresh_status)

    def _save(self):
        cfg = self.app.config
        cfg["connection_name"] = self.v_conn.get().strip()
        cfg["username"] = self.v_user.get().strip()
        cfg["password"] = self.v_pass.get()
        cfg["check_interval"] = self.v_interval.get()
        cfg["auto_redial"] = self.v_auto.get()
        cfg["autostart"] = self.v_start.get()
        save_config(cfg)
        set_autostart(cfg["autostart"])
        messagebox.showinfo("AutoDial", "设置已保存！", parent=self.win)

    def _manual_dial(self):
        cfg = self.app.config
        self.app.state = "dialing"
        ok = do_dial(cfg["connection_name"], cfg["username"], cfg["password"])
        self.app.state = "online" if ok else "offline"
        result = "✅ 拨号成功！" if ok else "❌ 拨号失败，请检查连接名称和凭据。"
        messagebox.showinfo("AutoDial", result, parent=self.win)

    def close(self):
        if self.win:
            self.win.destroy()
            self.win = None


# ── 主应用 ────────────────────────────────────────────────────────────────────
class AutoDialApp:
    def __init__(self):
        self.config = load_config()
        self.state = "offline"      # online / offline / dialing / stopped
        self._running = True
        self._settings = None
        self._icon = None
        self._monitor_thread = None

    # ── 托盘菜单 ──────────────────────────────────────────────────────────────
    def _build_icon(self):
        color_map = {"online": "#a6e3a1", "offline": "#f38ba8",
                     "dialing": "#f9e2af", "stopped": "#9399b2"}
        color = color_map.get(self.state, "#9399b2")

        menu = pystray.Menu(
            pystray.MenuItem("📋 打开设置", self._open_settings, default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                lambda item: "⏹ 停止监控" if self._running else "▶ 启动监控",
                self._toggle_monitor
            ),
            pystray.MenuItem("📡 立即重拨", self._immediate_dial),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("❌ 退出", self._quit),
        )
        img = make_icon(color)
        self._icon = pystray.Icon("AutoDial", img, "AutoDial 宽带助手", menu)

    def _update_icon(self):
        if self._icon:
            color_map = {"online": "#a6e3a1", "offline": "#f38ba8",
                         "dialing": "#f9e2af", "stopped": "#9399b2"}
            color = color_map.get(self.state, "#9399b2")
            self._icon.icon = make_icon(color)
            labels = {"online": "AutoDial ✅ 在线",
                      "offline": "AutoDial ❌ 断线",
                      "dialing": "AutoDial 🔄 重拨中…",
                      "stopped": "AutoDial ⏹ 已停止"}
            self._icon.title = labels.get(self.state, "AutoDial")

    # ── 菜单回调 ──────────────────────────────────────────────────────────────
    def _open_settings(self, icon=None, item=None):
        t = threading.Thread(target=self._run_settings, daemon=True)
        t.start()

    def _run_settings(self):
        sw = SettingsWindow(self)
        sw.open()

    def _toggle_monitor(self, icon=None, item=None):
        self._running = not self._running
        if self._running:
            self.state = "offline"
            self._start_monitor()
        else:
            self.state = "stopped"
        self._update_icon()

    def _immediate_dial(self, icon=None, item=None):
        cfg = self.config
        self.state = "dialing"
        self._update_icon()
        ok = do_dial(cfg["connection_name"], cfg["username"], cfg["password"])
        self.state = "online" if ok else "offline"
        self._update_icon()

    def _quit(self, icon=None, item=None):
        self._running = False
        if self._icon:
            self._icon.stop()

    # ── 监控线程 ──────────────────────────────────────────────────────────────
    def _start_monitor(self):
        self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._monitor_thread.start()

    def _monitor_loop(self):
        last_state = None
        while self._running:
            cfg = self.config
            # 双重检测：互联网连通 + rasdial 拨号状态
            internet_ok = is_internet_available()
            rasdial_ok = is_rasdial_connected(cfg["connection_name"])

            if internet_ok or rasdial_ok:
                self.state = "online"
                self._update_icon()
            else:
                self.state = "offline"
                self._update_icon()
                _log(f"OFFLINE: internet={internet_ok}, rasdial={rasdial_ok}")
                if cfg["auto_redial"] and cfg["connection_name"]:
                    self.state = "dialing"
                    self._update_icon()
                    ok = do_dial(cfg["connection_name"], cfg["username"], cfg["password"])
                    _log(f"REDIAL result: {'OK' if ok else 'FAIL'}")
                    self.state = "online" if ok else "offline"
                    self._update_icon()
            # 每次睡眠 1 秒，循环检查是否需要退出，以保证响应 _running=False
            for _ in range(cfg["check_interval"]):
                if not self._running:
                    return
                time.sleep(1)

    # ── 启动 ──────────────────────────────────────────────────────────────────
    def run(self):
        try:
            _log(f"START: conn='{self.config['connection_name']}', auto_redial={self.config['auto_redial']}, interval={self.config['check_interval']}s")
            self._build_icon()
            self._start_monitor()
            self._icon.run()   # 阻塞，直到退出
            _log("EXIT")
        except Exception as e:
            # 兜底：异常写入文件，避免 pythonw 下静默退出
            import traceback
            crash_log = Path(os.environ["APPDATA"]) / "AutoDial" / "crash.log"
            crash_log.parent.mkdir(parents=True, exist_ok=True)
            with open(crash_log, "a", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] CRASH:\n{traceback.format_exc()}\n")


# ── 入口 ──────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    # 将异常重定向到文件，pythonw 无控制台也能定位问题
    import traceback as _tb
    try:
        app = AutoDialApp()
        app.run()
    except Exception:
        crash_log = Path(os.environ["APPDATA"]) / "AutoDial" / "crash.log"
        crash_log.parent.mkdir(parents=True, exist_ok=True)
        with open(crash_log, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ENTRY CRASH:\n{_tb.format_exc()}\n")
