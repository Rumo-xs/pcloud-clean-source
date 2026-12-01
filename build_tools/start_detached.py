# -*- coding: utf-8 -*-
"""用 DETACHED_PROCESS 启动 web 服务与 adb daemon，使其脱离调用方进程树存活。"""
import os
import socket
import subprocess
import sys
import time

ROOT = r'<APP_ROOT>'
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
FLAGS = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def port_open(port, host='127.0.0.1', timeout=0.6):
    s = socket.socket()
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def main():
    adb = os.path.join(ROOT, 'external', 'bin', 'adb', 'adb.exe')
    py = os.path.join(ROOT, '.venv', 'Scripts', 'python.exe')
    log_path = os.path.join(ROOT, 'build_tools', '_server.log')

    print('adb  :', adb, os.path.isfile(adb), flush=True)
    print('py   :', py, os.path.isfile(py), flush=True)

    # 1) adb daemon
    if not port_open(5037):
        p1 = subprocess.Popen(
            [adb, 'start-server'], cwd=os.path.dirname(adb),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=FLAGS, close_fds=True)
        print('adb start-server pid=%d' % p1.pid, flush=True)
    else:
        print('5037 已在监听', flush=True)

    # 2) web 服务
    if port_open(5000):
        print('5000 已在监听，跳过启动', flush=True)
    else:
        log = open(log_path, 'wb')
        p2 = subprocess.Popen(
            [py, 'web_main.py'], cwd=ROOT,
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            creationflags=FLAGS, close_fds=True)
        print('web_main pid=%d (log: %s)' % (p2.pid, log_path), flush=True)

        for i in range(90):
            if port_open(5000):
                print('5000 ready after %ds' % i, flush=True)
                break
            time.sleep(1)
        else:
            print('5000 NOT ready in 90s', flush=True)
            try:
                with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
                    print('--- server log tail ---', flush=True)
                    print(f.read()[-1500:], flush=True)
            except OSError:
                pass
            return 1

    print('5037=%s 5000=%s' % (port_open(5037), port_open(5000)), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
