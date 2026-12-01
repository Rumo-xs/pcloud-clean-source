# -*- coding: utf-8 -*-
"""安装包 / 发布目录的敏感信息审计。

为什么要有这个：发布目录里 `data/` 虽然被排除，但密钥也可能藏在
- 源码/注释（被打进 pyd 的**字符串字面量**，注释通常被 Cython 丢掉）
- 前端 js/html（写死过 token 的情况很常见）
- 第三方 site-packages 自带的测试密钥（噪声，但要能区分）
- 打包脚本本身（构建机路径、临时口令）

用法：
    .venv/Scripts/python.exe build_tools/secrets_audit.py                    # 审安装包
    .venv/Scripts/python.exe build_tools/secrets_audit.py --src <目录>        # 审任意目录
    .venv/Scripts/python.exe build_tools/secrets_audit.py --src . --include-third-party
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import zipfile

# 高置信度：命中即真密钥（大小写敏感）
STRONG = [
    ('OpenAI/DeepSeek 风格 key', re.compile(rb'sk-[A-Za-z0-9]{20,}')),
    ('Anthropic key', re.compile(rb'sk-ant-[A-Za-z0-9\-_]{20,}')),
    ('HuggingFace token', re.compile(rb'hf_[A-Za-z0-9]{30,}')),
    ('AWS Access Key', re.compile(rb'AKIA[0-9A-Z]{16}')),
    ('GitHub token', re.compile(rb'gh[pousr]_[A-Za-z0-9]{30,}')),
    ('Google API key', re.compile(rb'AIza[0-9A-Za-z\-_]{35}')),
    ('Slack token', re.compile(rb'xox[baprs]-[0-9A-Za-z\-]{10,}')),
    ('Stripe key', re.compile(rb'[sr]k_live_[0-9A-Za-z]{20,}')),
    ('私钥块', re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----')),
    ('阿里云 AK', re.compile(rb'LTAI[0-9A-Za-z]{12,}')),
    ('腾讯云 SecretId', re.compile(rb'AKID[0-9A-Za-z]{32,}')),
]

# 中置信度：需要人工看上下文
WEAK = [
    ('疑似硬编码密码', re.compile(rb'(?i)(?:password|passwd|pwd)\s*[:=]\s*[\'"][^\'"\s]{4,}[\'"]')),
    ('疑似硬编码 token/key', re.compile(rb'(?i)(?:api[_-]?key|secret|token|access[_-]?key)\s*[:=]\s*[\'"][^\'"\s]{8,}[\'"]')),
    ('Authorization Bearer', re.compile(rb'(?i)bearer\s+[A-Za-z0-9\-_.]{20,}')),
    ('URL 内嵌口令', re.compile(rb'(?i)https?://[^/\s:@]{1,32}:[^/\s:@]{4,}@')),
]

TEXT_EXT = {'.py', '.pyi', '.js', '.mjs', '.cjs', '.ts', '.html', '.htm', '.json',
            '.txt', '.md', '.ini', '.cfg', '.conf', '.yaml', '.yml', '.toml',
            '.bat', '.cmd', '.ps1', '.sh', '.xml', '.css', '.log', '.env'}
BIN_EXT = {'.pyd', '.dll', '.exe', '.so', '.pak', '.asar', '.dat'}

THIRD_PARTY_MARKERS = ('site-packages', '\\lib\\', '/lib/', 'node_modules', '\\dlls\\')


def _is_third_party(name: str) -> bool:
    low = name.lower()
    return any(m in low for m in THIRD_PARTY_MARKERS)


def _scan_bytes(data: bytes, name: str, findings: list, third_party: bool):
    for label, pat in STRONG:
        for m in pat.finditer(data):
            findings.append(('HIGH', label, name, m.start(), m.group()[:120], third_party))
    for label, pat in WEAK:
        for m in pat.finditer(data):
            findings.append(('MED', label, name, m.start(), m.group()[:120], third_party))


def _context(data: bytes, pos: int, width: int = 60) -> str:
    lo = max(0, pos - width)
    hi = min(len(data), pos + width)
    chunk = data[lo:hi].decode('utf-8', 'replace')
    return chunk.replace('\r', ' ').replace('\n', ' ⏎ ')


def scan_zip(path: str, include_third_party: bool) -> list:
    findings = []
    z = zipfile.ZipFile(path)
    infos = z.infolist()
    print('扫描 %s：%d 个条目' % (os.path.basename(path), len(infos)))
    for info in infos:
        name = info.filename
        third = _is_third_party(name)
        if third and not include_third_party:
            continue
        ext = os.path.splitext(name)[1].lower()
        if ext not in TEXT_EXT and ext not in BIN_EXT:
            continue
        if info.file_size > 12 * 1024 * 1024:      # 大二进制跳过，避免误报与耗时
            continue
        try:
            with z.open(info) as f:
                data = f.read()
        except Exception:
            continue
        _scan_bytes(data, name, findings, third)
    return findings


def scan_dir(root: str, include_third_party: bool) -> list:
    findings = []
    for cur, dirs, names in os.walk(root):
        if not include_third_party:
            dirs[:] = [d for d in dirs
                       if d not in ('site-packages', 'node_modules', '.git', '__pycache__')]
        for n in names:
            ext = os.path.splitext(n)[1].lower()
            if ext not in TEXT_EXT and ext not in BIN_EXT:
                continue
            p = os.path.join(cur, n)
            try:
                if os.path.getsize(p) > 12 * 1024 * 1024:
                    continue
                with open(p, 'rb') as f:
                    data = f.read()
            except OSError:
                continue
            _scan_bytes(data, os.path.relpath(p, root), findings, _is_third_party(p))
    return findings


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', default=None, help='目录；不给则扫描安装包 exe')
    ap.add_argument('--include-third-party', action='store_true',
                    help='连 site-packages / node_modules 一起扫（噪声大）')
    ap.add_argument('--show', type=int, default=40)
    args = ap.parse_args(argv)

    if args.src:
        findings = scan_dir(args.src, args.include_third_party)
        subject = args.src
    else:
        exe = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           'edist', 'Smedia-Setup-1.0.0.exe')
        findings = scan_zip(exe, args.include_third_party)
        subject = os.path.basename(exe)

    high = [f for f in findings if f[0] == 'HIGH']
    med = [f for f in findings if f[0] == 'MED']

    print('\n高置信度命中 %d 条，可疑（需人工判断）%d 条' % (len(high), len(med)))
    for tag, label, name, pos, hit, third in (high + med)[:args.show]:
        print('  [%s] %-18s %s' % (tag, label, name))
        print('        %s' % hit.decode('utf-8', 'replace')[:110])
    if len(high) + len(med) > args.show:
        print('  … 还有 %d 条未显示（--show 调大）' % (len(high) + len(med) - args.show))
    return 1 if high else 0


if __name__ == '__main__':
    raise SystemExit(main())
