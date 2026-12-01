import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:webview_flutter/webview_flutter.dart';

import 'discovery.dart';
import 'state_store.dart';
import 'theme.dart';

/// 全屏 WebView：不套 AppBar —— 网页自己就有顶栏，再加一条会双重占位。
/// 进度用顶部 2px 线表示；主框架加载失败才切到错误页（子资源失败静默）。
class HomePage extends StatefulWidget {
  const HomePage({super.key, required this.server});

  final DiscoveredServer server;

  @override
  State<HomePage> createState() => _HomePageState();
}

class _HomePageState extends State<HomePage> with WidgetsBindingObserver {
  bool _isLargeScreen = false;
  bool _isPortrait = true;

  /// 当前应该用哪套布局：
  ///   大屏 + 横屏  → PC 布局（顶部导航）
  ///   其余（竖屏 / 手机）→ 移动布局（底部导航）
  ///
  /// 为什么不再强求系统转横屏：这台 vivo 的 ROM 会忽略
  /// `screenOrientation="landscape"`，连 `resizeableActivity=false` 也没用，
  /// `setPreferredOrientations` 同样被丢弃。与其和系统对抗，不如让布局自适应当前方向。
  String get _shellTag =>
      (_isLargeScreen && !_isPortrait) ? 'SmediaTablet/1.0' : 'SmediaPhone/1.0';

  late final WebViewController _controller;
  double _progress = 0;
  bool _failed = false;
  String _errorText = '';

  /// 移动端降级注入。
  ///
  /// `backdrop-filter` 在 Android WebView 上是**每帧重算的高斯模糊**，
  /// 顶栏/底栏/卡片只要覆盖这一层，滚动时就会持续掉帧。
  /// 只关这一项，其余视觉（渐变、阴影、动画）全部保留。
  static const String _perfJs = r"""
(function () {
  if (document.getElementById('__smedia_mobile_perf')) return;
  var s = document.createElement('style');
  s.id = '__smedia_mobile_perf';
  s.textContent =
    '*{-webkit-backdrop-filter:none!important;backdrop-filter:none!important;}' +
    'html{-webkit-text-size-adjust:100%;text-size-adjust:100%;}';
  document.head.appendChild(s);
})();
""";

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);

    // 不用 edgeToEdge：
    // 1) 内容会钻到状态栏下面，看起来和通知栏没有隔离；
    // 2) 网页按 100vh 算高度，底部 position:fixed 的导航会被顶到屏幕外。
    // 用普通模式，让系统把「状态栏 + 导航栏」从可用区域里扣掉。
    SystemChrome.setEnabledSystemUIMode(
      SystemUiMode.manual,
      overlays: SystemUiOverlay.values,
    );
    SystemChrome.setSystemUIOverlayStyle(const SystemUiOverlayStyle(
      statusBarColor: kBg,
      statusBarIconBrightness: Brightness.light,
      statusBarBrightness: Brightness.dark,
      systemNavigationBarColor: kBg,
      systemNavigationBarIconBrightness: Brightness.light,
    ));

    _controller = WebViewController()
      ..setJavaScriptMode(JavaScriptMode.unrestricted)
      ..setBackgroundColor(kBg)
      ..setNavigationDelegate(NavigationDelegate(
        onProgress: (p) => setState(() => _progress = p / 100.0),
        onPageStarted: (_) => setState(() {
          _failed = false;
          _errorText = '';
        }),
        onPageFinished: (url) async {
          if (mounted) setState(() => _progress = 1);
          _controller.runJavaScript(_perfJs).catchError((_) {});

          // 已登录但页面还没有令牌：领一个（否则永不经过 login 接口就永远没有令牌）
          if (!url.contains('/login')) {
            // onPageFinished 常在外层 302 跳转途中触发，这时 runJavaScript 会被丢弃。
            // 等页面稳定下来再执行，服务端日志实测这里差 1.5s 就能从 401 变成 200。
            await Future<void>.delayed(const Duration(milliseconds: 1500));
            await _controller.runJavaScript(_claimTokenJs).catchError((_) {});
            await Future<void>.delayed(const Duration(milliseconds: 900));
          }

          // 每次加载完都刷新令牌快照，保证"随时被杀"都有备份
          await _persistDeviceToken();

          // 停在登录页且本地有令牌：注入后重载，页面 JS 会拿它换会话
          if (!_tokenRestored && url.contains('/login')) {
            _tokenRestored = true;
            if (await _restoreDeviceToken()) {
              await _controller.reload();
            }
          }
        },
        onWebResourceError: (e) {
          if (e.isForMainFrame ?? true) {
            setState(() {
              _failed = true;
              _errorText = e.description;
            });
          }
        },
      ));

    _applyDeviceProfileThenLoad();
  }

  /// 大屏（平板 / 折叠屏展开）默认走 PC 布局。
  ///
  /// 服务端 `_is_mobile()` 只认 UA，而 WebView 默认 UA 含 "Mobile"：
  /// 这台设备 CSS 宽 825px（2064÷2.5），却会被渲染成单列手机版 ——
  /// 信息密度低、要放大才看得清。把 " Mobile" 换成 " Tablet"，
  /// 服务端 tablet 分支直接返回 False，整站走 PC 模板。
  /// Cookie 落盘 / 恢复。
  ///
  /// 为什么不能指望系统 WebView 自己持久化：
  /// 它的 Cookie 是**异步刷盘**的，用户从"最近任务"里划掉、或系统清后台时，
  /// 写盘往往还没完成，进程一死 Cookie 就没了，下次打开又要重新登录。
  /// 这里在每次页面加载完成后主动 dump 一份到 SharedPreferences，
  /// 启动时先注入再加载页面。
  /// 设备令牌（localStorage 里的 `smedia_device_token`）。
  ///
  /// 为什么不再用 WebView 的 session cookie：
  /// 它是 **HttpOnly**，Dart 读不到；而 `WebViewCookieManager` 对 IP 形式的 host
  /// 读写都不可靠（`getCookies()` 经常直接返回空），之前那套等于空转。
  /// 现在改由服务端在登录时额外签发一个普通字符串令牌，页面存进 localStorage，
  /// App 直接读写 localStorage 就能把它带走。
  static const String _kTokenKey = 'smedia_device_token';
  bool _tokenRestored = false;

  /// 已登录状态下主动向服务端领一个令牌写进 localStorage。
  /// 否则用户只要一直保持登录，就永远不经过 /api/auth/login，拿不到令牌。
  ///
  /// 三个细节都是必需的：
  ///   · 绝对 URL：相对路径在重定向/空白页阶段可能解析不到正确 origin
  ///   · credentials:'include'：确保带上刚下发的 session cookie
  ///   · 失败重试：onPageFinished 触发时 cookie 可能还没进入请求上下文，
  ///     第一次常常 401（服务端日志实测），隔 800ms 再试一次就好
  static const String _claimTokenJs = r"""
(function(){
  try {
    if (localStorage.getItem('smedia_device_token')) return;
  } catch(e) { return; }
  var url = location.origin + '/api/auth/device_token';
  var tries = 0;
  function attempt() {
    tries++;
    fetch(url, {credentials: 'include', cache: 'no-store'})
      .then(function(r){ return r.ok ? r.json() : null; })
      .then(function(d){
        if (d && d.device_token) {
          try { localStorage.setItem('smedia_device_token', d.device_token); } catch(e) {}
        } else if (tries < 4) {
          setTimeout(attempt, 800);
        }
      })
      .catch(function(){
        if (tries < 4) setTimeout(attempt, 800);
      });
  }
  attempt();
})();
""";

  Future<void> _persistDeviceToken() async {
    try {
      final raw = (await _controller.runJavaScriptReturningResult(
              'localStorage.getItem("$_kTokenKey")'))
          .toString();
      final data = await StateStore.load();
      if (raw.isEmpty || raw == 'null') {
        // 页面里已经没有令牌（刚退出登录 / 被服务端清掉）：
        // 同步清掉本地副本，否则下次启动又会被自动登回去，表现为"退不出去"。
        if (((data['device_token'] ?? '') as String).isNotEmpty) {
          data.remove('device_token');
          await StateStore.save(data);
        }
        return;
      }
      var token = raw;
      if (token.length >= 2 && token.startsWith('"') && token.endsWith('"')) {
        token = token.substring(1, token.length - 1);
      }
      if (token.isEmpty || token == 'null') return;
      await StateStore.patch({'device_token': token});
    } catch (_) {}
  }

  /// 把本地令牌写回页面 localStorage；返回是否真的注入了。
  Future<bool> _restoreDeviceToken() async {
    try {
      final data = await StateStore.load();
      final token = (data['device_token'] ?? '') as String;
      if (token.isEmpty) return false;
      // 页面里已有值就不重复写，避免无限 reload
      final cur = (await _controller.runJavaScriptReturningResult(
              'localStorage.getItem("$_kTokenKey")'))
          .toString();
      if (cur.isNotEmpty && cur != 'null') return false;
      await _controller.runJavaScript(
          'try{localStorage.setItem("$_kTokenKey", ${jsonEncode(token)});}catch(e){}');
      return true;
    } catch (_) {
      return false;
    }
  }

  bool _profileReady = false;

  Future<Size> _waitScreenSize() async {
    var size = Size.zero;
    for (var i = 0; i < 10; i++) {
      final view = WidgetsBinding.instance.platformDispatcher.views.first;
      size = view.physicalSize / view.devicePixelRatio;
      if (size.width > 0 && size.height > 0) return size;
      await Future<void>.delayed(const Duration(milliseconds: 50));
    }
    return size;
  }

  /// 把 UA 上的设备标记刷成当前档位；reload=true 时重载页面让服务端重选模板。
  Future<void> _syncDeviceTag({bool reload = false}) async {
    try {
      // 必须加超时：WebView 刚创建、还没 attach 时 getUserAgent() 会一直挂着，
      // 把后面的 loadRequest 堵死 —— 表现就是启动后永久黑屏。
      final ua = await _controller
          .getUserAgent()
          .timeout(const Duration(seconds: 2));
      if (ua == null || ua.isEmpty) return;
      final base = ua
          .replaceAll(' SmediaTablet/1.0', '')
          .replaceAll(' SmediaPhone/1.0', '');
      await _controller
          .setUserAgent('$base $_shellTag')
          .timeout(const Duration(seconds: 2));
      if (reload) {
        await _controller.reload();
      }
    } catch (_) {}
  }

  Future<void> _applyDeviceProfileThenLoad() async {
    final size = await _waitScreenSize();
    _isLargeScreen = size.shortestSide >= 600;
    _isPortrait = size.height >= size.width;
    _profileReady = true;

    await _syncDeviceTag();
    if (!mounted) return;
    await _controller.loadRequest(Uri.parse('${widget.server.baseUrl}/'));
  }

  @override
  void didChangeMetrics() {
    if (!_profileReady) return;
    final view = WidgetsBinding.instance.platformDispatcher.views.first;
    final size = view.physicalSize / view.devicePixelRatio;
    if (size.width <= 0 || size.height <= 0) return;

    final large = size.shortestSide >= 600;
    final portrait = size.height >= size.width;
    if (large == _isLargeScreen && portrait == _isPortrait) return;

    final before = _shellTag;
    _isLargeScreen = large;
    _isPortrait = portrait;
    if (_shellTag == before) return;

    // 真的跨了档位（PC ↔ 移动）：换 UA 并重载，让服务端重新挑模板
    _syncDeviceTag(reload: true);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  Future<void> _reload() async {
    setState(() {
      _failed = false;
      _errorText = '';
      _progress = 0;
    });
    await _controller.reload();
  }

  /// 回连接页（只在"连不上服务端"的错误页里用）。
  Future<void> _leave() async {
    if (mounted) Navigator.of(context).pop();
  }

  /// 返回键：单次留在应用内，2 秒内连按两次才退出。
  ///
  /// 不能走 `_controller.goBack()`：登录之后 WebView 的历史栈是
  /// `/login` → `/`，后退一步正好退回登录页，用户会以为"被退出登录了"，
  /// 但会话其实还在（Cookie 没清）。
  ///
  /// 也不该一次就退：网页里点进子页后想回退一步是很常见的误触。
  DateTime? _lastBackAt;

  Future<void> _handleBackPressed() async {
    final now = DateTime.now();
    final last = _lastBackAt;
    if (last == null || now.difference(last) > const Duration(seconds: 2)) {
      _lastBackAt = now;
      if (mounted) {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(
            const SnackBar(
              content: Text('再按一次退出应用'),
              duration: Duration(seconds: 2),
              behavior: SnackBarBehavior.floating,
            ),
          );
      }
      return;
    }
    // 连按第二次：只 finish 当前 Activity，会话 Cookie 保留，下次进来仍免登录
    await SystemNavigator.pop();
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) async {
        if (didPop) return;
        await _handleBackPressed();
      },
      child: Scaffold(
        backgroundColor: kBg,
        // 键盘弹起时不要让 Flutter 重排整棵子树：
        // Scaffold 缩高 → WebView 尺寸变化 → 网页触发 reflow + 重新布局，
        // 在登录页这种整屏表单上就是"一点输入框就卡一下"。
        // 保持 false 后由 Android 自己的 adjustResize 处理，网页按原生方式滚动。
        resizeToAvoidBottomInset: false,
        // 顶部不再让内容穿透状态栏；底部避让手势条，网页的底部导航才能完整露出
        body: SafeArea(
          child: Stack(
            children: [
              if (!_failed) WebViewWidget(controller: _controller),
              if (_failed) _ErrorView(
                server: widget.server,
                detail: _errorText,
                onRetry: _reload,
                onBack: _leave,
              ),
              if (_progress < 1 && !_failed)
                Positioned(
                  top: 0,
                  left: 0,
                  right: 0,
                  child: LinearProgressIndicator(
                    value: _progress == 0 ? null : _progress,
                    minHeight: 2,
                    backgroundColor: Colors.transparent,
                    valueColor: const AlwaysStoppedAnimation<Color>(kCyan),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _ErrorView extends StatelessWidget {
  const _ErrorView({
    required this.server,
    required this.detail,
    required this.onRetry,
    required this.onBack,
  });

  final DiscoveredServer server;
  final String detail;
  final Future<void> Function() onRetry;
  final Future<void> Function() onBack;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 28),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(Icons.wifi_off_rounded, size: 44, color: Color(0xFF8A93A8)),
            const SizedBox(height: 14),
            const Text('连不上服务端',
                style: TextStyle(fontSize: 17, fontWeight: FontWeight.w600)),
            const SizedBox(height: 10),
            Text(
              '${server.baseUrl}\n${detail.isEmpty ? '请确认电脑上的 Smedia 仍在运行' : detail}',
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 12.5, height: 1.7, color: Color(0xFFA6AEC2)),
            ),
            const SizedBox(height: 24),
            FilledButton.icon(
              onPressed: onRetry,
              icon: const Icon(Icons.refresh, size: 18),
              label: const Text('重试'),
              style: FilledButton.styleFrom(backgroundColor: kAccent),
            ),
            TextButton(onPressed: onBack, child: const Text('返回，换一台服务器')),
          ],
        ),
      ),
    );
  }
}
