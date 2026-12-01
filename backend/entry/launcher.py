"""Smedia 启动控制台
一键启动 / 停止私有云服务，追踪运行时启动的子进程
"""
import os
import sys
import time
import queue
import socket
import threading
import subprocess
import webbrowser
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

# 统一从 paths.py 导入路径常量
from src.base.paths import (
    PROJECT_ROOT, SERVER_CONFIG_FILE, LOG_APP_FILE
)

APP_DIR = os.path.dirname(os.path.abspath(__file__))  # 保留用于 ENTRY_SCRIPT 定位
ENTRY_SCRIPT = os.path.join(APP_DIR, 'web_main.py')
SERVER_CONFIG = SERVER_CONFIG_FILE
LOG_FILE = LOG_APP_FILE

# 系统启动后可能拉起的子进程关键字（用于清理残留进程）
KNOWN_CHILD_KEYWORDS = [
    'go2rtc.exe',
    'ffmpeg.exe',
    'ffprobe.exe',
    'downloader.exe',
    'aria2c.exe',
    '7z.exe',
    'face_landmarker',
]


def read_server_port():
    """从 server_config.json 读取端口"""
    try:
        if os.path.exists(SERVER_CONFIG):
            import json
            with open(SERVER_CONFIG, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
            return int(cfg.get('port', 5000))
    except Exception:
        pass
    return 5000


def is_port_open(port, timeout=1.0):
    """检查端口是否已被监听"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            return s.connect_ex(('127.0.0.1', port)) == 0
    except Exception:
        return False


def get_local_ips():
    """获取本机局域网 IP"""
    ips = []
    try:
        out = subprocess.check_output(
            'ipconfig', shell=True, text=True,
            encoding='utf-8', errors='replace',
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        )
        import re
        for m in re.finditer(r'(?:IPv4|IP Address)[^\n]*?:\s*(\d+\.\d+\.\d+\.\d+)', out):
            ip = m.group(1)
            if ip and not ip.startswith('127.') and not ip.startswith('169.254') and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


def collect_descendants(root_pid):
    """使用 psutil 收集进程及其所有后代 PID"""
    pids = set()
    if not HAS_PSUTIL:
        return pids
    try:
        root = psutil.Process(root_pid)
        pids.add(root.pid)
        for child in root.children(recursive=True):
            pids.add(child.pid)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass
    return pids


def collect_known_residues():
    """扫描系统中残留的已知子进程（按进程名匹配）"""
    pids = set()
    if not HAS_PSUTIL:
        return pids
    keywords = [k.lower() for k in KNOWN_CHILD_KEYWORDS]
    try:
        for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
            try:
                name = (proc.info.get('name') or '').lower()
                cmdline = ' '.join(proc.info.get('cmdline') or []).lower()
                if any(k in name for k in keywords):
                    pids.add(proc.info['pid'])
                elif APP_DIR.lower().replace('\\', '/') in cmdline.replace('\\', '/'):
                    pids.add(proc.info['pid'])
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except Exception:
        pass
    return pids


def kill_pids(pids, timeout=3):
    """逐个终止进程 PID 集合"""
    if not HAS_PSUTIL:
        return 0
    killed = 0
    for pid in pids:
        try:
            proc = psutil.Process(pid)
            proc.terminate()
            killed += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        except Exception:
            continue

    # 等待并强杀
    time.sleep(0.5)
    for pid in pids:
        try:
            proc = psutil.Process(pid)
            if proc.is_running():
                proc.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
        except Exception:
            pass
    return killed


class Launcher:
    def __init__(self, root):
        self.root = root
        self.root.title('Smedia 启动控制台')
        self.root.geometry('820x560')
        self.root.minsize(720, 480)

        self.proc = None
        self.log_queue = queue.Queue()
        self.tracked_pids = set()
        self.port = read_server_port()

        self._build_ui()
        self._poll_log_queue()
        self._refresh_status()
        self._refresh_process_list()

    def _build_ui(self):
        # 颜色
        bg = '#0d1117'
        card = '#161b22'
        text = '#e6edf3'
        text2 = '#8b95a8'
        border = '#252a34'
        accent = '#4f9dff'
        success = '#2ed573'
        danger = '#ff4757'
        warning = '#ffa502'

        self.root.configure(bg=bg)
        style = ttk.Style()
        style.theme_use('clam')
        style.configure('TFrame', background=bg)
        style.configure('Card.TFrame', background=card, relief='flat', borderwidth=1)
        style.configure('TLabel', background=bg, foreground=text, font=('Microsoft YaHei UI', 10))
        style.configure('Card.TLabel', background=card, foreground=text, font=('Microsoft YaHei UI', 10))
        style.configure('Muted.TLabel', background=bg, foreground=text2, font=('Microsoft YaHei UI', 9))
        style.configure('Title.TLabel', background=bg, foreground=text, font=('Microsoft YaHei UI', 14, 'bold'))
        style.configure('Status.TLabel', background=card, foreground=success, font=('Microsoft YaHei UI', 11, 'bold'))
        style.configure('TButton', font=('Microsoft YaHei UI', 10), padding=(12, 6))
        style.configure('Primary.TButton', font=('Microsoft YaHei UI', 10, 'bold'))
        style.configure('Treeview', background=card, foreground=text, fieldbackground=card,
                         borderwidth=0, font=('Consolas', 9), rowheight=26)
        style.configure('Treeview.Heading', background=bg, foreground=text2,
                         font=('Microsoft YaHei UI', 9, 'bold'), relief='flat')
        style.map('Treeview', background=[('selected', accent)], foreground=[('selected', '#fff')])

        # ===== 顶部 =====
        top = ttk.Frame(self.root, style='TFrame', padding=(16, 12, 16, 6))
        top.pack(fill='x')

        ttk.Label(top, text='Smedia 启动控制台', style='Title.TLabel').pack(side='left')
        self.status_label = ttk.Label(top, text='●  未运行', style='Status.TLabel')
        self.status_label.pack(side='right')

        # ===== 中部主区 =====
        main = ttk.Frame(self.root, style='TFrame', padding=(16, 6, 16, 6))
        main.pack(fill='both', expand=True)
        main.columnconfigure(0, weight=1)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(0, weight=3)
        main.rowconfigure(1, weight=2)

        # 左侧：服务信息 + 操作按钮
        left = ttk.Frame(main, style='Card.TFrame', padding=12)
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 6))
        ttk.Label(left, text='服务信息', style='Card.TLabel',
                  font=('Microsoft YaHei UI', 11, 'bold')).pack(anchor='w', pady=(0, 8))

        info = ttk.Frame(left, style='Card.TFrame')
        info.pack(fill='x')
        ttk.Label(info, text='访问地址（本机）', style='Muted.TLabel').grid(row=0, column=0, sticky='w', padx=2, pady=3)
        self.local_url_label = ttk.Label(
            info, text=f'http://127.0.0.1:{self.port}', style='Card.TLabel',
            foreground=accent, font=('Consolas', 10, 'bold')
        )
        self.local_url_label.grid(row=0, column=1, sticky='w', padx=8, pady=3)

        ttk.Label(info, text='局域网地址', style='Muted.TLabel').grid(row=1, column=0, sticky='w', padx=2, pady=3)
        self.lan_urls = ttk.Label(info, text='(启动后显示)', style='Card.TLabel', font=('Consolas', 9))
        self.lan_urls.grid(row=1, column=1, sticky='w', padx=8, pady=3)

        ttk.Label(info, text='工作目录', style='Muted.TLabel').grid(row=2, column=0, sticky='w', padx=2, pady=3)
        ttk.Label(info, text=PROJECT_ROOT, style='Card.TLabel', font=('Consolas', 8),
                  foreground=text2).grid(row=2, column=1, sticky='w', padx=8, pady=3)

        ttk.Label(info, text='Python', style='Muted.TLabel').grid(row=3, column=0, sticky='w', padx=2, pady=3)
        ttk.Label(info, text=sys.executable, style='Card.TLabel', font=('Consolas', 8),
                  foreground=text2).grid(row=3, column=1, sticky='w', padx=8, pady=3)

        info.columnconfigure(1, weight=1)

        ttk.Separator(left, orient='horizontal').pack(fill='x', pady=12)

        # 操作按钮
        btn_frame = ttk.Frame(left, style='Card.TFrame')
        btn_frame.pack(fill='x')
        self.start_btn = tk.Button(
            btn_frame, text='  启动服务', bg=success, fg='#0d1117',
            activebackground='#26c463', activeforeground='#0d1117',
            font=('Microsoft YaHei UI', 10, 'bold'), relief='flat',
            cursor='hand2', padx=18, pady=8, command=self.start_service,
        )
        self.start_btn.pack(side='left', padx=(0, 6))
        self.stop_btn = tk.Button(
            btn_frame, text='  停止服务', bg=danger, fg='#fff',
            activebackground='#e8454f', activeforeground='#fff',
            font=('Microsoft YaHei UI', 10, 'bold'), relief='flat',
            cursor='hand2', padx=18, pady=8, command=self.stop_service,
        )
        self.stop_btn.pack(side='left', padx=6)
        self.browser_btn = tk.Button(
            btn_frame, text='  打开浏览器', bg=card, fg=text,
            activebackground='#252a34', activeforeground=text,
            font=('Microsoft YaHei UI', 10), relief='flat', bd=1,
            cursor='hand2', padx=12, pady=8, command=self.open_browser,
        )
        self.browser_btn.pack(side='left', padx=6)

        self.kill_residue_btn = tk.Button(
            btn_frame, text='  清理残留进程', bg=card, fg=warning,
            activebackground='#252a34', activeforeground=warning,
            font=('Microsoft YaHei UI', 10), relief='flat', bd=1,
            cursor='hand2', padx=12, pady=8, command=self.kill_residue,
        )
        self.kill_residue_btn.pack(side='right', padx=(6, 0))

        # 提示
        hint = ttk.Label(
            left,
            text='提示：首次启动请使用「启动服务」；结束时点击「停止服务」可关闭系统并清理残留子进程。',
            style='Muted.TLabel', wraplength=380, justify='left'
        )
        hint.pack(anchor='w', pady=(14, 0))

        # 右侧：进程列表
        right = ttk.Frame(main, style='Card.TFrame', padding=12)
        right.grid(row=0, column=1, sticky='nsew', padx=(6, 0))
        ttk.Label(right, text='运行时进程', style='Card.TLabel',
                  font=('Microsoft YaHei UI', 11, 'bold')).pack(anchor='w', pady=(0, 8))

        cols = ('pid', 'name', 'status')
        self.proc_tree = ttk.Treeview(right, columns=cols, show='headings', height=10)
        self.proc_tree.heading('pid', text='PID')
        self.proc_tree.heading('name', text='名称')
        self.proc_tree.heading('status', text='状态')
        self.proc_tree.column('pid', width=70, anchor='center')
        self.proc_tree.column('name', width=200, anchor='w')
        self.proc_tree.column('status', width=80, anchor='center')
        self.proc_tree.tag_configure('root', foreground=accent)
        self.proc_tree.tag_configure('child', foreground=text)
        self.proc_tree.tag_configure('residue', foreground=warning)
        self.proc_tree.pack(fill='both', expand=True)

        # 底部：日志
        log_frame = ttk.Frame(main, style='Card.TFrame', padding=12)
        log_frame.grid(row=1, column=0, columnspan=2, sticky='nsew', pady=(6, 0))
        log_header = ttk.Frame(log_frame, style='Card.TFrame')
        log_header.pack(fill='x')
        ttk.Label(log_header, text='运行日志', style='Card.TLabel',
                  font=('Microsoft YaHei UI', 11, 'bold')).pack(side='left')
        self.clear_log_btn = tk.Button(
            log_header, text='清空', bg=card, fg=text2,
            activebackground='#252a34', activeforeground=text,
            font=('Microsoft YaHei UI', 9), relief='flat', bd=0,
            cursor='hand2', padx=10, pady=2, command=self.clear_log,
        )
        self.clear_log_btn.pack(side='right')

        self.log_text = scrolledtext.ScrolledText(
            log_frame, height=10, bg='#0a0d12', fg='#cdd9e5',
            insertbackground='#cdd9e5', font=('Consolas', 9),
            relief='flat', borderwidth=0, state='disabled',
        )
        self.log_text.pack(fill='both', expand=True, pady=(8, 0))

        # 底部状态栏
        bottom = ttk.Frame(self.root, style='TFrame', padding=(16, 4, 16, 8))
        bottom.pack(fill='x')
        self.port_status = ttk.Label(bottom, text=f'端口 {self.port}: 未监听', style='Muted.TLabel')
        self.port_status.pack(side='left')
        self.psutil_status = ttk.Label(
            bottom,
            text=f'psutil: {"已启用" if HAS_PSUTIL else "未安装（请 pip install psutil 以获得完整进程清理能力）"}',
            style='Muted.TLabel'
        )
        self.psutil_status.pack(side='right')

    # ========== 日志 ==========
    def _log(self, msg, level='info'):
        ts = time.strftime('%H:%M:%S')
        self.log_queue.put((ts, msg, level))

    def _poll_log_queue(self):
        try:
            while True:
                ts, msg, level = self.log_queue.get_nowait()
                self._append_log(ts, msg, level)
        except queue.Empty:
            pass
        self.root.after(80, self._poll_log_queue)

    def _append_log(self, ts, msg, level):
        colors = {
            'info': '#cdd9e5',
            'ok': '#2ed573',
            'warn': '#ffa502',
            'err': '#ff4757',
            'dim': '#6b7a94',
        }
        color = colors.get(level, colors['info'])
        prefix_map = {'info': '·', 'ok': '✓', 'warn': '!', 'err': '×', 'dim': '-'}
        prefix = prefix_map.get(level, '·')
        self.log_text.configure(state='normal')
        self.log_text.insert('end', f'[{ts}] {prefix} {msg}\n')
        # 着色最后一行
        line_start = self.log_text.index('end-2c linestart')
        line_end = self.log_text.index('end-1c')
        tag = f'c-{level}-{ts}'
        self.log_text.tag_configure(tag, foreground=color)
        self.log_text.tag_add(tag, line_start, line_end)
        # 限制行数
        line_count = int(self.log_text.index('end-1c').split('.')[0])
        if line_count > 1000:
            self.log_text.delete('1.0', f'{line_count - 1000}.0')
        self.log_text.see('end')
        self.log_text.configure(state='disabled')

    def clear_log(self):
        self.log_text.configure(state='normal')
        self.log_text.delete('1.0', 'end')
        self.log_text.configure(state='disabled')

    # ========== 状态 ==========
    def _refresh_status(self):
        if self.proc and self.proc.poll() is None:
            self.status_label.configure(text='●  运行中', foreground='#2ed573')
            self.start_btn.configure(state='disabled', bg='#2a3a2f')
        else:
            self.status_label.configure(text='●  未运行', foreground='#6b7a94')
            self.start_btn.configure(state='normal', bg='#2ed573')

        port_open = is_port_open(self.port)
        if port_open:
            self.port_status.configure(text=f'端口 {self.port}: 已监听', foreground='#2ed573')
        else:
            self.port_status.configure(text=f'端口 {self.port}: 未监听', foreground='#6b7a94')
        self.root.after(1500, self._refresh_status)

    def _refresh_process_list(self):
        rows = []
        # 根进程
        if self.proc and self.proc.poll() is None:
            rows.append((self.proc.pid, 'web_main.py (主进程)', '运行中', 'root'))
            # 子进程
            for pid in collect_descendants(self.proc.pid):
                if HAS_PSUTIL:
                    try:
                        p = psutil.Process(pid)
                        name = p.name()
                        rows.append((pid, name, '运行中' if p.is_running() else '退出', 'child'))
                    except Exception:
                        pass

        # 残留进程
        residues = collect_known_residues()
        if residues:
            for pid in residues:
                if any(r[0] == pid for r in rows):
                    continue
                if HAS_PSUTIL:
                    try:
                        p = psutil.Process(pid)
                        name = p.name()
                        rows.append((pid, name + ' (残留)', '运行中', 'residue'))
                    except Exception:
                        pass

        # 重建列表
        for item in self.proc_tree.get_children():
            self.proc_tree.delete(item)
        for pid, name, status, tag in sorted(rows, key=lambda x: x[0]):
            self.proc_tree.insert('', 'end', values=(pid, name, status), tags=(tag,))

        self.root.after(2000, self._refresh_process_list)

    # ========== 启动 ==========
    def start_service(self):
        if self.proc and self.proc.poll() is None:
            self._log('服务已在运行', 'warn')
            return

        if not os.path.exists(ENTRY_SCRIPT):
            self._log(f'找不到入口脚本: {ENTRY_SCRIPT}', 'err')
            messagebox.showerror('启动失败', f'找不到入口脚本:\n{ENTRY_SCRIPT}')
            return

        self._log(f'正在启动服务: {ENTRY_SCRIPT}', 'info')
        try:
            env = os.environ.copy()
            env['PYTHONIOENCODING'] = 'utf-8'
            env['PYTHONUNBUFFERED'] = '1'
            self.proc = subprocess.Popen(
                [sys.executable, ENTRY_SCRIPT],
                cwd=PROJECT_ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            )
            self.tracked_pids = {self.proc.pid}
            self._log(f'已启动主进程 PID={self.proc.pid}', 'ok')

            # 异步读 stdout
            threading.Thread(target=self._read_proc_output, daemon=True).start()

            # 轮询启动状态
            self.root.after(500, self._wait_for_startup)

        except Exception as e:
            self._log(f'启动失败: {e}', 'err')
            messagebox.showerror('启动失败', str(e))

    def _wait_for_startup(self):
        if is_port_open(self.port):
            self._log(f'服务已就绪，端口 {self.port} 已监听', 'ok')
            self._show_access_urls()
        else:
            if self.proc and self.proc.poll() is None:
                self.root.after(800, self._wait_for_startup)
            else:
                self._log('服务启动失败（进程已退出）', 'err')

    def _show_access_urls(self):
        ips = get_local_ips()
        if ips:
            text = ' / '.join(f'http://{ip}:{self.port}' for ip in ips[:2])
            self.lan_urls.configure(text=text)
        else:
            self.lan_urls.configure(text='(未检测到局域网 IP)')

    def _read_proc_output(self):
        try:
            for line in iter(self.proc.stdout.readline, b''):
                if not line:
                    break
                try:
                    text = line.decode('utf-8', errors='replace').rstrip()
                except Exception:
                    text = str(line)
                # 简化：将 print 的 log 通过队列发送
                if text.strip():
                    self.log_queue.put((time.strftime('%H:%M:%S'), text, 'dim'))
        except Exception:
            pass
        finally:
            self.log_queue.put((time.strftime('%H:%M:%S'), '主进程 stdout 关闭', 'dim'))

    # ========== 停止 ==========
    def stop_service(self):
        if not self.proc or self.proc.poll() is not None:
            # 即使主进程没了，也尝试清理残留
            self._log('主进程未运行，检查残留进程...', 'warn')
            self.kill_residue()
            return

        self._log('正在停止服务...', 'warn')
        target_pids = set()

        # 收集主进程及其所有后代
        if HAS_PSUTIL:
            target_pids = collect_descendants(self.proc.pid)
            target_pids.add(self.proc.pid)
        else:
            target_pids = {self.proc.pid}

        # 收集系统中残留的已知子进程
        residues = collect_known_residues()
        if residues:
            self._log(f'发现 {len(residues)} 个残留子进程', 'warn')
            target_pids.update(residues)

        killed = 0
        if HAS_PSUTIL:
            killed = kill_pids(target_pids)
        else:
            # 回退：仅结束主进程
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass

        self._log(f'已终止 {killed or len(target_pids)} 个相关进程', 'ok')
        self.proc = None
        self.tracked_pids = set()

    def kill_residue(self):
        """仅清理残留进程，不影响主进程（如果正在运行则不清理）"""
        if self.proc and self.proc.poll() is None:
            self._log('服务正在运行，请先停止服务再清理残留', 'warn')
            return
        residues = collect_known_residues()
        if not residues:
            self._log('未发现残留进程', 'ok')
            return
        self._log(f'正在清理 {len(residues)} 个残留进程...', 'warn')
        if HAS_PSUTIL:
            kill_pids(residues)
            self._log('残留进程清理完成', 'ok')
        else:
            self._log('psutil 未安装，无法清理残留', 'err')

    def open_browser(self):
        if not is_port_open(self.port):
            self._log('服务尚未启动，无法打开浏览器', 'warn')
            messagebox.showwarning('提示', '服务尚未启动')
            return
        url = f'http://127.0.0.1:{self.port}'
        try:
            webbrowser.open(url)
            self._log(f'已打开浏览器: {url}', 'ok')
        except Exception as e:
            self._log(f'打开浏览器失败: {e}', 'err')

    def on_close(self):
        if self.proc and self.proc.poll() is None:
            if not messagebox.askyesno('确认退出', '服务正在运行，是否同时停止服务？'):
                self.root.destroy()
                return
            self.stop_service()
        self.root.destroy()


def main():
    root = tk.Tk()
    app = Launcher(root)
    root.protocol('WM_DELETE_WINDOW', app.on_close)
    root.mainloop()


if __name__ == '__main__':
    main()
