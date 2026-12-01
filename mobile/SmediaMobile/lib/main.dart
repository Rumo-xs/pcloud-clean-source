import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'discovery.dart';
import 'home.dart';
import 'state_store.dart';
import 'theme.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const SmediaApp());
  // 平板锁横屏。必须等首帧之后——Activity 还没 attach 时
  // SystemChrome.setPreferredOrientations 会被静默丢弃（实测在 main() 里调无效）。
  WidgetsBinding.instance.addPostFrameCallback((_) {
    try {
      final view = WidgetsBinding.instance.platformDispatcher.views.first;
      final size = view.physicalSize / view.devicePixelRatio;
      if (size.shortestSide >= 600) {
        SystemChrome.setPreferredOrientations([
          DeviceOrientation.landscapeLeft,
          DeviceOrientation.landscapeRight,
        ]);
      } else {
        // manifest 里是 sensorLandscape（保证平板启动瞬间就是横的），
        // 手机上必须显式改回竖屏，否则手机会跟着横过来。
        SystemChrome.setPreferredOrientations([
          DeviceOrientation.portraitUp,
        ]);
      }
    } catch (_) {}
  });
}

class SmediaApp extends StatelessWidget {
  const SmediaApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Smedia',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        brightness: Brightness.dark,
        scaffoldBackgroundColor: kBg,
        colorScheme: const ColorScheme.dark(
          primary: kAccent,
          secondary: kCyan,
          surface: Color(0xFF1C1C1E),
        ),
        useMaterial3: true,
      ),
      home: const ConnectPage(),
    );
  }
}

enum _Phase { searching, manual, failed }

class ConnectPage extends StatefulWidget {
  const ConnectPage({super.key});

  @override
  State<ConnectPage> createState() => _ConnectPageState();
}

class _ConnectPageState extends State<ConnectPage> {
  final _discovery = DiscoveryService();
  final _manualCtrl = TextEditingController();

  _Phase _phase = _Phase.searching;
  String _hint = '正在局域网内查找 Smedia 服务…';
  DiscoveredServer? _found;

  @override
  void initState() {
    super.initState();
    _autoConnect();
  }

  @override
  void dispose() {
    _manualCtrl.dispose();
    super.dispose();
  }

  static const _kLastServer = 'last_server';

  /// 上次连过的地址先试：命中就省掉一轮广播等待（约 3s）。
  Future<DiscoveredServer?> _tryRemembered() async {
    try {
      final data = await StateStore.load();
      var host = (data['host'] ?? '') as String;
      var port = (data['port'] as num?)?.toInt() ?? 0;
      var scheme = (data['scheme'] ?? 'http').toString().toLowerCase();
      if (scheme != 'http' && scheme != 'https') scheme = 'http';

      // 兼容旧版本：之前存在 SharedPreferences 里的 'last_server'。
      // 旧实现走 apply() 异步落盘，强杀进程会丢 —— 但只要能读到就迁移过来，
      // 省得用户被迫重输一次地址。
      if (host.isEmpty) {
        try {
          final prefs = await SharedPreferences.getInstance();
          final saved = prefs.getString('last_server');
          if (saved != null && saved.isNotEmpty) {
            final parts = saved.split(':');
            host = parts[0];
            port = int.tryParse(parts.length > 1 ? parts[1] : '') ?? 5000;
            if (host.isNotEmpty) {
              await StateStore.patch({'host': host, 'port': port, 'scheme': scheme});
            }
          }
        } catch (_) {}
      }

      if (host.isEmpty) return null;
      final server = DiscoveredServer(
        host: host,
        port: port > 0 ? port : 5000,
        scheme: scheme,
      );
      return await _discovery.probe(server) ? server : null;
    } catch (_) {
      return null;
    }
  }

  Future<void> _remember(DiscoveredServer server) async {
    // StateStore 走 writeAsString(flush: true)，返回即已落盘
    debugPrint('[Connect] 记住地址 ${server.host}:${server.port}');
    await StateStore.patch({
      'host': server.host,
      'port': server.port,
      'scheme': server.scheme,
    });
  }

  Future<void> _autoConnect() async {
    setState(() {
      _phase = _Phase.searching;
      _hint = '正在局域网内查找 Smedia 服务…';
    });
    final remembered = await _tryRemembered();
    if (!mounted) return;
    if (remembered != null) {
      _enter(remembered);
      return;
    }
    final server = await _discovery.discover();
    if (!mounted) return;
    if (server == null) {
      setState(() {
        _phase = _Phase.failed;
        _hint = '没有找到服务。确认电脑上的 Smedia 已启动，且「允许局域网访问」是开着的。';
      });
      return;
    }
    _enter(server);
  }

  Future<void> _enter(DiscoveredServer server) async {
    setState(() => _found = server);
    // 必须 await：以前是 fire-and-forget，用户进去后立刻清后台，
    // SharedPreferences 还没落盘，下次打开 IP/端口就没了。
    await _remember(server);
    if (!mounted) return;
    Navigator.of(context).push(
      MaterialPageRoute(builder: (_) => HomePage(server: server)),
    );
  }

  Future<void> _connectManual() async {
    final raw = _manualCtrl.text.trim();
    if (raw.isEmpty) return;
    final hasScheme = raw.contains('://');
    final uri = Uri.tryParse(hasScheme ? raw : 'http://$raw');
    if (uri == null || uri.host.isEmpty) {
      setState(() => _hint = '地址格式不对，示例：192.168.1.7:5000');
      return;
    }
    final scheme = (hasScheme ? uri.scheme : 'http').toLowerCase();
    if (scheme != 'http' && scheme != 'https') {
      setState(() => _hint = '仅支持 http:// 或 https:// 地址');
      return;
    }
    final port = uri.hasPort
        ? uri.port
        : (hasScheme ? (scheme == 'https' ? 443 : 80) : 5000);
    setState(() => _hint = '正在连接 $scheme://${uri.host}:$port…');
    final server = DiscoveredServer(
      host: uri.host,
      port: port,
      scheme: scheme,
    );
    if (await _discovery.probe(server)) {
      if (mounted) _enter(server);
    } else {
      if (mounted) setState(() => _hint = '连不上 ${server.baseUrl}，检查 IP / 端口 / 防火墙');
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.symmetric(horizontal: 28, vertical: 32),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const _Logo(),
                const SizedBox(height: 18),
                const Text(
                  'Smedia',
                  style: TextStyle(fontSize: 28, fontWeight: FontWeight.w600, letterSpacing: 0.5),
                ),
                const SizedBox(height: 6),
                const Text(
                  '私有云媒体中心',
                  style: TextStyle(fontSize: 13, color: Color(0xFF8A93A8)),
                ),
                const SizedBox(height: 40),
                if (_phase == _Phase.searching) const _SearchingIndicator(),
                const SizedBox(height: 16),
                Text(
                  _hint,
                  textAlign: TextAlign.center,
                  style: const TextStyle(fontSize: 13, height: 1.7, color: Color(0xFFA6AEC2)),
                ),
                const SizedBox(height: 28),
                if (_phase == _Phase.failed)
                  FilledButton.icon(
                    onPressed: _autoConnect,
                    icon: const Icon(Icons.refresh, size: 18),
                    label: const Text('重新搜索'),
                    style: FilledButton.styleFrom(
                      backgroundColor: kAccent,
                      padding: const EdgeInsets.symmetric(horizontal: 22, vertical: 14),
                    ),
                  ),
                if (_phase == _Phase.failed && _found != null) const SizedBox(height: 8),
                const SizedBox(height: 10),
                TextButton(
                  onPressed: () => setState(() => _phase = _Phase.manual),
                  child: const Text('手动输入地址', style: TextStyle(color: Color(0xFF8A93A8))),
                ),
                if (_phase == _Phase.manual) ...[
                  const SizedBox(height: 12),
                  TextField(
                    controller: _manualCtrl,
                    keyboardType: TextInputType.url,
                    autocorrect: false,
                    decoration: const InputDecoration(
                      hintText: '192.168.1.7:5000',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                    onSubmitted: (_) => _connectManual(),
                  ),
                  const SizedBox(height: 10),
                  OutlinedButton(
                    onPressed: _connectManual,
                    child: const Text('连接'),
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _Logo extends StatelessWidget {
  const _Logo();

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 76,
      height: 76,
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(20),
        gradient: const LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [kAccent, kCyan],
        ),
        boxShadow: [
          BoxShadow(color: kCyan.withOpacity(0.28), blurRadius: 26, offset: const Offset(0, 8)),
        ],
      ),
      child: const Icon(Icons.cloud_queue, size: 40, color: Colors.white),
    );
  }
}

class _SearchingIndicator extends StatelessWidget {
  const _SearchingIndicator();

  @override
  Widget build(BuildContext context) {
    return const SizedBox(
      width: 26,
      height: 26,
      child: CircularProgressIndicator(strokeWidth: 2.4, color: kCyan),
    );
  }
}
