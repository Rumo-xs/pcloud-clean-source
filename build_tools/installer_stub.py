# -*- coding: utf-8 -*-
"""Smedia 安装器（安装包 exe 的"程序部分"）。

构建方式见 build_tools/make_installer.py：
    这个脚本被 PyInstaller 打成 ~12MB 的 stub.exe，
    然后把 payload.zip **追加**到 stub.exe 末尾 —— 得到一个自包含的安装包。
    运行时 zipfile 能直接读 `sys.executable`（ZIP 允许前面有任意前缀数据），
    所以不需要解包到临时目录再解压，也不用二次压缩。

支持命令行（便于自动化验证）：
    Smedia-Setup.exe /S [/D=<安装目录>] [/NOLAUNCH]
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

APP_NAME = 'Smedia'
APP_VERSION = '1.0.0'
PUBLISHER = 'Smedia'
EXE_NAME = 'smedia.exe'
UNINST_KEY = r'Software\Microsoft\Windows\CurrentVersion\Uninstall\Smedia'


# ---------------------------------------------------------------- 路径与自读

def payload_zip() -> zipfile.ZipFile:
    return zipfile.ZipFile(sys.executable, 'r')


def default_dir() -> str:
    base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    return os.path.join(base, 'Programs', APP_NAME)


def total_uncompressed(z: zipfile.ZipFile) -> int:
    return sum(i.file_size for i in z.infolist())


# ---------------------------------------------------------------- 安装动作

def extract(z: zipfile.ZipFile, dest: str, progress=None) -> None:
    """逐个成员解压，边解边报进度（0.0~1.0）。"""
    infos = z.infolist()
    total = sum(i.file_size for i in infos) or 1
    done = 0
    for info in infos:
        z.extract(info, dest)
        done += info.file_size
        if progress:
            progress(min(1.0, done / total))


def make_shortcut(lnk_path: str, target: str, workdir: str, desc: str = '') -> bool:
    """用 ctypes 直接调 IShellLinkW + IPersistFile 写 .lnk。

    不走 WScript.Shell + cscript：脚本宿主在很多机器上被安全策略拦掉，
    装完没有快捷方式会让用户以为装坏了。这里纯进程内 COM，无外部进程。
    失败只返回 False，不打断安装。
    """
    import ctypes
    from ctypes import POINTER, byref, c_int, c_ubyte, c_ulong, c_void_p, c_wchar_p
    ole32 = ctypes.oledll.ole32

    class GUID(ctypes.Structure):
        _fields_ = [('Data1', c_ulong), ('Data2', ctypes.c_ushort),
                    ('Data3', ctypes.c_ushort), ('Data4', c_ubyte * 8)]

    def guid(text):
        a, b, c, d, e = text.strip('{}').split('-')
        g = GUID()
        g.Data1, g.Data2, g.Data3 = int(a, 16), int(b, 16), int(c, 16)
        for i, byte in enumerate(bytes.fromhex(d + e)):
            g.Data4[i] = byte
        return g

    def call(obj, index, restype, *argtypes):
        vt = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
        return ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)(vt[index])

    clsid = guid('{00021401-0000-0000-C000-000000000046}')
    iid_link = guid('{000214F9-0000-0000-C000-000000000046}')
    iid_file = guid('{0000010B-0000-0000-C000-000000000046}')
    try:
        ole32.CoInitialize(None)
        psl = c_void_p()
        hr = ole32.CoCreateInstance(byref(clsid), None, 1, byref(iid_link), byref(psl))
        if hr != 0 or not psl:
            return False
        try:
            call(psl, 20, ctypes.c_long, c_wchar_p)(psl, target)
            call(psl, 9, ctypes.c_long, c_wchar_p)(psl, workdir)
            call(psl, 7, ctypes.c_long, c_wchar_p)(psl, desc or APP_NAME)
            call(psl, 17, ctypes.c_long, c_wchar_p, c_int)(psl, target, 0)
            ppf = c_void_p()
            call(psl, 0, ctypes.c_long, POINTER(GUID), POINTER(c_void_p))(
                psl, byref(iid_file), byref(ppf))
            if not ppf:
                return False
            try:
                return call(ppf, 6, ctypes.c_long, c_wchar_p, c_int)(ppf, lnk_path, 1) == 0
            finally:
                call(ppf, 2, c_ulong)(ppf)
        finally:
            call(psl, 2, c_ulong)(psl)
    except Exception:
        return False


def start_menu_dir() -> str:
    base = os.environ.get('APPDATA') or os.path.expanduser('~')
    return os.path.join(base, 'Microsoft', 'Windows', 'Start Menu', 'Programs')


def desktop_dir() -> str:
    # 桌面可能被 OneDrive 重定向，优先问注册表
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders')
        val, _ = winreg.QueryValueEx(key, 'Desktop')
        return os.path.expandvars(val)
    except Exception:
        return os.path.join(os.path.expanduser('~'), 'Desktop')


def write_uninstall_bat(dest: str) -> str:
    """轻量卸载器：删快捷方式/注册表/自身目录。"""
    path = os.path.join(dest, 'uninstall.bat')
    content = (
        '@echo off\r\n'
        'chcp 65001 >nul\r\n'
        'echo 正在卸载 Smedia...\r\n'
        'taskkill /f /im smedia-ui.exe >nul 2>&1\r\n'
        'taskkill /f /im smedia.exe >nul 2>&1\r\n'
        'del /f /q "%USERPROFILE%\\Desktop\\Smedia.lnk" >nul 2>&1\r\n'
        'del /f /q "%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\Smedia\\Smedia.lnk" >nul 2>&1\r\n'
        'rmdir /s /q "%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\Smedia" >nul 2>&1\r\n'
        'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\Smedia" /f >nul 2>&1\r\n'
        'echo 正在删除程序目录...\r\n'
        'start "" cmd /c "timeout /t 1 >nul & rmdir /s /q \\"%~dp0\\""\r\n'
        'exit\r\n'
    )
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(content)
    return path


def write_registry(dest: str, uninstall_bat: str) -> None:
    import winreg
    exe = os.path.join(dest, EXE_NAME)
    key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINST_KEY)
    vals = {
        'DisplayName': APP_NAME,
        'DisplayVersion': APP_VERSION,
        'Publisher': PUBLISHER,
        'InstallLocation': dest,
        'DisplayIcon': exe,
        'UninstallString': '"%s"' % uninstall_bat,
        'NoModify': 1,
        'NoRepair': 1,
    }
    for name, value in vals.items():
        if isinstance(value, int):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, value)
        else:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    winreg.CloseKey(key)


def install(z: zipfile.ZipFile, dest: str, desktop_lnk: bool = True,
            progress=None) -> str:
    dest = os.path.normpath(os.path.abspath(dest))   # 兜住 / 与 // 混用（命令行传参常见）
    os.makedirs(dest, exist_ok=True)
    extract(z, dest, progress)

    exe = os.path.join(dest, EXE_NAME)
    sm_dir = os.path.join(start_menu_dir(), APP_NAME)
    os.makedirs(sm_dir, exist_ok=True)
    make_shortcut(os.path.join(sm_dir, APP_NAME + '.lnk'), exe, dest, APP_NAME)
    if desktop_lnk:
        make_shortcut(os.path.join(desktop_dir(), APP_NAME + '.lnk'), exe, dest, APP_NAME)

    bat = write_uninstall_bat(dest)
    try:
        write_registry(dest, bat)
    except Exception:
        pass
    return exe


# ---------------------------------------------------------------- 图形界面

def run_gui(z: zipfile.ZipFile) -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title('%s %s 安装程序' % (APP_NAME, APP_VERSION))
    root.resizable(False, False)
    try:
        root.iconbitmap(default='')
    except Exception:
        pass

    pad = {'padx': 18, 'pady': 6}
    tk.Label(root, text=APP_NAME, font=('Segoe UI', 18, 'bold')).pack(anchor='w', padx=18, pady=(16, 0))
    tk.Label(root, text='私有云媒体管理系统  v%s' % APP_VERSION,
             fg='#666').pack(anchor='w', padx=18)

    box = tk.Frame(root)
    box.pack(fill='x', **pad)
    tk.Label(box, text='安装目录').pack(anchor='w')
    row = tk.Frame(box)
    row.pack(fill='x', pady=(4, 0))
    var_dir = tk.StringVar(value=default_dir())
    entry = tk.Entry(row, textvariable=var_dir, width=52)
    entry.pack(side='left', fill='x', expand=True)

    def browse():
        p = filedialog.askdirectory(initialdir=var_dir.get() or default_dir())
        if p:
            var_dir.set(os.path.normpath(p))

    tk.Button(row, text='浏览…', command=browse, width=8).pack(side='left', padx=(6, 0))

    var_desktop = tk.BooleanVar(value=True)
    var_run = tk.BooleanVar(value=True)
    tk.Checkbutton(root, text='创建桌面快捷方式', variable=var_desktop).pack(anchor='w', padx=18)
    tk.Checkbutton(root, text='安装完成后启动 Smedia', variable=var_run).pack(anchor='w', padx=18)

    status = tk.Label(root, text='', fg='#555')
    status.pack(anchor='w', padx=18, pady=(10, 0))
    bar = ttk.Progressbar(root, length=524, mode='determinate', maximum=100)
    bar.pack(padx=18, pady=(4, 10))

    btns = tk.Frame(root)
    btns.pack(fill='x', padx=18, pady=(0, 16))
    btn_install = tk.Button(btns, text='开始安装', width=12)
    btn_install.pack(side='right')
    btn_cancel = tk.Button(btns, text='取消', width=10, command=root.destroy)
    btn_cancel.pack(side='right', padx=(0, 8))

    state = {'done': False, 'exe': ''}

    def worker():
        dest = var_dir.get().strip() or default_dir()
        try:
            os.makedirs(dest, exist_ok=True)
        except OSError as e:
            messagebox.showerror('无法创建目录', str(e))
            btn_install.config(state='normal')
            return

        def on_progress(p):
            root.after(0, lambda: (bar.configure(value=p * 100),
                                   status.config(text='正在安装… %d%%' % int(p * 100))))

        try:
            exe = install(z, dest, desktop_lnk=var_desktop.get(), progress=on_progress)
        except Exception as e:  # noqa: BLE001
            root.after(0, lambda: messagebox.showerror('安装失败', '%s' % e))
            root.after(0, lambda: btn_install.config(state='normal'))
            return

        state['done'] = True
        state['exe'] = exe

        def finish():
            bar.configure(value=100)
            status.config(text='安装完成')
            btn_install.config(text='完成', command=root.destroy)
            btn_cancel.pack_forget()
            if var_run.get():
                try:
                    subprocess.Popen([exe], cwd=os.path.dirname(exe))
                except Exception:
                    pass

        root.after(0, finish)

    def start():
        btn_install.config(state='disabled')
        import threading
        threading.Thread(target=worker, daemon=True).start()

    btn_install.config(command=start)
    root.mainloop()
    return 0


# ---------------------------------------------------------------- 静默安装

def run_silent(args) -> int:
    dest = default_dir()
    desktop = True
    launch = True
    for a in args:
        low = a.lower()
        if low.startswith('/d='):
            dest = a[3:].strip('"')
        elif low == '/nodesktop':
            desktop = False
        elif low == '/nolaunch':
            launch = False
    z = payload_zip()
    exe = install(z, dest, desktop_lnk=desktop)
    print('installed to', dest)
    print('files', len(z.infolist()))
    if launch:
        subprocess.Popen([exe], cwd=dest)
    return 0


def main(argv) -> int:
    if any(a.lower().startswith('/s') for a in argv):
        return run_silent(argv)
    return run_gui(payload_zip())


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
