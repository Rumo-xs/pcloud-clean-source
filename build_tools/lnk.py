# -*- coding: utf-8 -*-
"""纯 ctypes 创建 Windows 快捷方式（.lnk），不依赖 cscript / pywin32。

为什么不用 WScript.Shell + cscript：目标机器上常被安全策略拦（本机构建环境就直接拦 cscript），
装完没快捷方式用户会以为装坏了。这里直接调 IShellLinkW + IPersistFile，纯进程内 COM。

vtable 索引（IUnknown 占 0..2）：
  IShellLinkW: 3 GetPath … 7 SetDescription … 9 SetWorkingDirectory …
               17 SetIconLocation … 20 SetPath
  IPersistFile: 3 GetClassID 4 IsDirty 5 Load 6 Save 7 SaveCompleted 8 GetCurFile
"""
from __future__ import annotations

import ctypes
from ctypes import POINTER, byref, c_int, c_ubyte, c_ulong, c_void_p, c_wchar_p

ole32 = ctypes.oledll.ole32
CLSCTX_INPROC_SERVER = 1
HRESULT = ctypes.c_long
W = c_wchar_p


class GUID(ctypes.Structure):
    _fields_ = [('Data1', c_ulong), ('Data2', ctypes.c_ushort),
                ('Data3', ctypes.c_ushort), ('Data4', c_ubyte * 8)]

    @classmethod
    def parse(cls, text: str) -> 'GUID':
        a, b, c, d, e = text.strip('{}').split('-')
        g = cls()
        g.Data1 = int(a, 16)
        g.Data2 = int(b, 16)
        g.Data3 = int(c, 16)
        for i, byte in enumerate(bytes.fromhex(d + e)):
            g.Data4[i] = byte
        return g


CLSID_SHELLLINK = GUID.parse('{00021401-0000-0000-C000-000000000046}')
IID_ISHELLLINKW = GUID.parse('{000214F9-0000-0000-C000-000000000046}')
IID_IPERSISTFILE = GUID.parse('{0000010B-0000-0000-C000-000000000046}')

_initialized = False


def _init_com() -> None:
    global _initialized
    if not _initialized:
        try:
            ole32.CoInitialize(None)
        except OSError:
            pass
        _initialized = True


def _fn(obj, index, restype, *argtypes):
    vtable = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
    return proto(vtable[index])


def make_lnk(lnk_path: str, target: str, workdir: str,
             icon: str = None, desc: str = '') -> str:
    """创建 .lnk；返回写入的路径。失败抛 OSError。"""
    _init_com()
    psl = c_void_p()
    hr = ole32.CoCreateInstance(byref(CLSID_SHELLLINK), None, CLSCTX_INPROC_SERVER,
                                byref(IID_ISHELLLINKW), byref(psl))
    if hr != 0 or not psl:
        raise OSError('CoCreateInstance(ShellLink) 0x%08x' % (hr & 0xFFFFFFFF))
    try:
        _fn(psl, 20, HRESULT, W)(psl, target)                    # SetPath
        _fn(psl, 9, HRESULT, W)(psl, workdir)                    # SetWorkingDirectory
        _fn(psl, 7, HRESULT, W)(psl, desc or '')                 # SetDescription
        _fn(psl, 17, HRESULT, W, c_int)(psl, icon or target, 0)   # SetIconLocation

        ppf = c_void_p()
        _fn(psl, 0, HRESULT, POINTER(GUID), POINTER(c_void_p))(
            psl, byref(IID_IPERSISTFILE), byref(ppf))
        if not ppf:
            raise OSError('QueryInterface(IPersistFile) 失败')
        try:
            hr = _fn(ppf, 6, HRESULT, W, c_int)(ppf, lnk_path, 1)  # Save
            if hr != 0:
                raise OSError('IPersistFile.Save 0x%08x' % (hr & 0xFFFFFFFF))
        finally:
            _fn(ppf, 2, c_ulong)(ppf)                              # Release
    finally:
        _fn(psl, 2, c_ulong)(psl)                                  # Release
    return lnk_path


if __name__ == '__main__':
    import os
    import sys
    out = sys.argv[1]
    make_lnk(out, r'C:\Windows\System32\notepad.exe', r'C:\Windows', desc='Smedia lnk test')
    print('created %s (%d bytes)' % (out, os.path.getsize(out)))
