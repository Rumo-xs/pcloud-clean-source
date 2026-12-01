# -*- coding: utf-8 -*-
"""局域网服务发现（UDP 广播应答）。

手机 App 启动时不知道服务端 IP，逐个扫网段又慢又吵。这里让服务端主动"应答吆喝"：

    客户端 → 广播 UDP 5289:  {"magic":"SMEDIA_DISCOVER","v":1}
    服务端 → 单播回给发送方:  {"magic":"SMEDIA_HERE","v":1,"host":"192.168.1.7",
                              "port":5000,"name":"Smedia","version":"1.0.0"}

设计约束：
- **只在开启局域网访问时监听**（host == 0.0.0.0）。只本机模式不该在网段里露头。
- 只应答**私有网段**来源（10/8、172.16/12、192.168/16、169.254/16），公网来的包直接丢。
- 回包里的 `host` 用"面向该客户端的本地地址"（connect 一个 UDP socket 再 getsockname），
  多网卡机器上不会回错 IP。
- 端口被占用 / 权限失败一律**静默降级**：发现服务挂了不影响主服务。
"""
from __future__ import annotations

import json
import ipaddress
import logging
import os
import socket
import threading

MAGIC_REQ = 'SMEDIA_DISCOVER'
MAGIC_ACK = 'SMEDIA_HERE'
DEFAULT_PORT = 5289          # UDP 发现端口，固定值：客户端不配置也能找到
# 多播组：广播(255.255.255.255)不跨路由器，手机和电脑落在不同网段时收不到。
# 部分网关会转发 IGMP，多播能覆盖到隔壁网段；同网段下则与广播等价。
MULTICAST_GROUP = '239.255.77.89'
_LOOPBACK_OK = {'127.0.0.1', '::1'}

_log = logging.getLogger('lan_discovery')
_thread = None
_thread_lock = threading.Lock()


def _is_private(addr: str) -> bool:
    """只回应内网来源（含回环与链路本地，方便本机自测）。"""
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    return ip.is_private or ip.is_link_local


def _local_ip_towards(peer_ip: str) -> str:
    """取「本机到该客户端」的出口地址 —— 多网卡时这一步决定回哪个 IP。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((peer_ip, 9))          # UDP connect 不发包，只选路
        return s.getsockname()[0]
    except OSError:
        return '127.0.0.1'
    finally:
        s.close()


def _candidate_ips(primary: str) -> list:
    """回包给客户端的候选地址列表：路由选出的那个排第一，其余本机私网地址依次兜底。

    为什么要给一串：多网卡机器（Hyper-V / WSL / VMware 虚拟网卡）上，
    默认路由的出口不一定是手机能到的那个网段。客户端按顺序试，第一个 HTTP 通的就用。
    """
    out = []
    if primary and primary not in out:
        out.append(primary)
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip in out or ip.startswith('127.'):
                continue
            try:
                if not ipaddress.ip_address(ip).is_private:
                    continue
            except ValueError:
                continue
            out.append(ip)
    except OSError:
        pass
    return out[:4]


def _serve(bind_port: int, http_port: int, app_name: str, version: str,
           lan_enabled):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, 'SO_BROADCAST'):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(('0.0.0.0', bind_port))
    except OSError as e:
        _log.warning('发现服务未启动（UDP %s 不可用）: %s', bind_port, e)
        try:
            sock.close()
        finally:
            return

    _log.info('局域网发现已监听 UDP %s（HTTP 端口 %s）', bind_port, http_port)

    # 加入多播组。失败只记 debug：多播是「跨网段的额外机会」，不是必需能力。
    try:
        mreq = socket.inet_aton(MULTICAST_GROUP) + socket.inet_aton('0.0.0.0')
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        _log.info('发现服务已加入多播组 %s', MULTICAST_GROUP)
    except OSError as e:
        _log.debug('多播加入失败（不影响广播发现）: %s', e)

    while True:
        try:
            data, addr = sock.recvfrom(2048)
        except OSError:
            continue
        if not _is_private(addr[0]):
            continue
        try:
            if lan_enabled and not lan_enabled():
                continue                      # 用户在设置里关了局域网 → 不再应答
        except Exception:
            pass
        try:
            text = data.decode('utf-8', 'replace')
            if MAGIC_REQ not in text:
                continue
            payload = json.loads(text) if text.strip().startswith('{') else {}
        except Exception:
            continue
        primary = _local_ip_towards(addr[0])
        reply = {
            'magic': MAGIC_ACK,
            'v': 1,
            'name': app_name,
            'host': primary,
            'hosts': _candidate_ips(primary),
            'port': http_port,
            'scheme': 'http',
            'version': version,
            'pid': os.getpid(),
        }
        try:
            sock.sendto(json.dumps(reply, ensure_ascii=False).encode('utf-8'), addr)
        except OSError:
            pass


def start(http_port: int, app_name: str = 'Smedia', version: str = '1.0.0',
          bind_port: int = None, lan_enabled=None) -> bool:
    """启动发现服务（幂等）。返回是否真的起了线程。"""
    global _thread
    with _thread_lock:
        if _thread is not None and _thread.is_alive():
            return False
        port = int(bind_port or os.environ.get('SMEDIA_DISCOVERY_PORT') or DEFAULT_PORT)
        _thread = threading.Thread(
            target=_serve, args=(port, http_port, app_name, version, lan_enabled),
            name='lan-discovery', daemon=True)
        _thread.start()
        return True
