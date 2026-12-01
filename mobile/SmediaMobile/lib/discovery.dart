import 'dart:async';
import 'dart:convert';
import 'dart:io';

/// 一台被发现的服务端。
class DiscoveredServer {
  final String host;
  final int port;
  final String scheme;
  final String name;
  final String version;
  final List<String> hosts;

  const DiscoveredServer({
    required this.host,
    required this.port,
    this.scheme = 'http',
    this.name = 'Smedia',
    this.version = '',
    this.hosts = const [],
  });

  String get baseUrl => '$scheme://$host:$port';

  @override
  String toString() => '$name @ $baseUrl';
}

/// 局域网发现：UDP 广播/多播 → 服务端单播应答 → HTTP 探活。
///
/// 协议（服务端 `backend/entry/lan_discovery.py`）：
///   客户端发包 UDP 5289: {"magic":"SMEDIA_DISCOVER","v":1}
///   服务端单播回:        {"magic":"SMEDIA_HERE","host":"192.168.1.7",
///                        "hosts":[...],"port":5000,"name":"Smedia","version":"1.0.0"}
///
/// 为什么要三种发法：
///   - 255.255.255.255：本子网广播，最通用，但**不跨路由器**；
///   - 多播 239.255.77.89：部分网关会转发 IGMP，能覆盖到隔壁网段；
///   - 单播候选：拿到上次地址后直接探，不依赖任何发现协议。
///
/// 为什么还要 HTTP 探活：多网卡机器会回一串候选 IP（含 Hyper-V/WSL 虚拟网卡），
/// 手机能收到包不代表能连上那个地址，必须逐个试到通为止。
class DiscoveryService {
  static const int discoverPort = 5289;
  static const String _magicReq = 'SMEDIA_DISCOVER';
  static const String _magicAck = 'SMEDIA_HERE';
  static const String _multicastGroup = '239.255.77.89';

  /// 广播一轮，返回**第一个 HTTP 通的**服务端；都不通返回 null。
  Future<DiscoveredServer?> discover({
    Duration window = const Duration(seconds: 5),
    Duration probeTimeout = const Duration(milliseconds: 2500),
  }) async {
    final found = <DiscoveredServer>[];
    RawDatagramSocket? socket;
    try {
      socket = await RawDatagramSocket.bind(InternetAddress.anyIPv4, 0);
      socket.broadcastEnabled = true;
      // 加入多播组；部分机型/网络会拒绝，失败不影响广播
      try {
        socket.joinMulticast(InternetAddress(_multicastGroup));
      } catch (_) {}

      final done = Completer<void>();
      socket.listen((event) {
        if (event != RawSocketEvent.read) return;
        // 一次事件可能攒了多个包，读干净
        for (var i = 0; i < 8; i++) {
          final dg = socket?.receive();
          if (dg == null) break;
          final server = _parse(dg.data);
          if (server != null) found.add(server);
        }
      });

      final payload = utf8.encode('{"magic":"$_magicReq","v":1}');

      void blast() {
        try {
          socket?.send(payload, InternetAddress('255.255.255.255'), discoverPort);
        } catch (_) {}
        try {
          socket?.send(payload, InternetAddress(_multicastGroup), discoverPort);
        } catch (_) {}
      }

      // 发两轮：UDP 有丢包，且服务端可能在第一轮时还没 bind
      blast();
      final retry = Timer(const Duration(milliseconds: 1200), blast);

      Timer(window, () {
        if (!done.isCompleted) done.complete();
      });
      await done.future;
      retry.cancel();
    } on SocketException {
      return null;
    } finally {
      socket?.close();
    }

    if (found.isEmpty) return null;

    // 候选地址去重：同一个服务端可能从多个网卡各回一次
    final candidates = <String, DiscoveredServer>{};
    for (final s in found) {
      final hosts = s.hosts.isEmpty ? [s.host] : s.hosts;
      for (final h in hosts) {
        candidates.putIfAbsent('${s.scheme}://$h:${s.port}', () => DiscoveredServer(
              host: h,
              port: s.port,
              scheme: s.scheme,
              name: s.name,
              version: s.version,
              hosts: hosts,
            ));
      }
    }

    // 并发探活，第一个通的就用。
    // 为什么不能顺序试：Windows 上常有 Hyper-V/WSL 虚拟网卡（如 172.18.x），
    // 服务端会把它排在 hosts 首位，真正的局域网 IP 排第二。
    return _firstReachable(candidates.values.toList(), probeTimeout);
  }

  Future<DiscoveredServer?> _firstReachable(
      List<DiscoveredServer> servers, Duration timeout) async {
    if (servers.isEmpty) return null;
    final done = Completer<DiscoveredServer?>();
    var pending = servers.length;
    for (final s in servers) {
      _probe(s, timeout).then((ok) {
        if (ok && !done.isCompleted) done.complete(s);
        pending--;
        if (pending == 0 && !done.isCompleted) done.complete(null);
      }).catchError((_) {
        pending--;
        if (pending == 0 && !done.isCompleted) done.complete(null);
      });
    }
    return done.future;
  }

  /// 直接探一个地址（手动输入/上次记住的地址用）。
  ///
  /// 给 3s：手机冷启时首包 DNS/ARP 解析 + TLS-less 的 HTTP 握手，
  /// 1.2s 在弱信号下很容易误判成"连不上"。
  Future<bool> probe(DiscoveredServer server,
          {Duration timeout = const Duration(seconds: 3)}) =>
      _probe(server, timeout);

  DiscoveredServer? _parse(List<int> raw) {
    try {
      final map = jsonDecode(utf8.decode(raw)) as Map<String, dynamic>;
      if (map['magic'] != _magicAck) return null;
      final host = (map['host'] ?? '') as String;
      final port = (map['port'] as num?)?.toInt() ?? 0;
      if (host.isEmpty || port <= 0) return null;
      final hosts = (map['hosts'] as List?)
              ?.map((e) => e.toString())
              .where((e) => e.isNotEmpty)
              .toList() ??
          <String>[];
      final scheme = (map['scheme'] ?? 'http').toString().toLowerCase();
      if (scheme != 'http' && scheme != 'https') return null;
      return DiscoveredServer(
        host: host,
        port: port,
        scheme: scheme,
        name: (map['name'] ?? 'Smedia') as String,
        version: (map['version'] ?? '') as String,
        hosts: hosts,
      );
    } catch (_) {
      return null;
    }
  }

  Future<bool> _probe(DiscoveredServer server, Duration timeout) async {
    final client = HttpClient()..connectionTimeout = timeout;
    try {
      final req = await client
          .getUrl(Uri.parse('${server.baseUrl}/login'))
          .timeout(timeout);
      final resp = await req.close().timeout(timeout);
      await resp.drain<void>();
      // 200 = 登录页；302 = 已登录跳首页。两个都算活。
      return resp.statusCode == 200 || resp.statusCode == 302;
    } catch (_) {
      return false;
    } finally {
      client.close(force: true);
    }
  }
}
