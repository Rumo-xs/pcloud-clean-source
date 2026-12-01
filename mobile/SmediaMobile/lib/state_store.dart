import 'dart:convert';

import 'package:flutter/services.dart';

/// 会话状态持久化（地址 + Cookie），走 Android 原生的 `SharedPreferences.commit()`。
///
/// 为什么不用 shared_preferences 插件：它内部是 `Editor.apply()`，**异步写盘**。
/// 用户 HOME 回桌面、再从最近任务划掉时，很多 ROM 会直接 kill 进程，
/// 写入还没落到磁盘就一起丢了 —— 表现为"下次打开连 IP 都要重填"。
///
/// 原生 `commit()` 是同步写，`invokeMethod` 返回即代表数据已经在磁盘上。
class StateStore {
  static const MethodChannel _channel = MethodChannel('cn.smedia/store');
  static const String _key = 'session';

  static Future<Map<String, dynamic>> load() async {
    try {
      final raw = await _channel.invokeMethod<String>('get', {'key': _key});
      if (raw == null || raw.isEmpty) return <String, dynamic>{};
      final m = jsonDecode(raw);
      return m is Map<String, dynamic> ? m : <String, dynamic>{};
    } catch (_) {
      return <String, dynamic>{};
    }
  }

  static Future<void> save(Map<String, dynamic> data) async {
    try {
      await _channel.invokeMethod<bool>('put', {
        'key': _key,
        'value': jsonEncode(data),
      });
    } catch (_) {}
  }

  /// 只覆盖指定字段，其余保留
  static Future<void> patch(Map<String, dynamic> changes) async {
    final cur = await load();
    cur.addAll(changes);
    await save(cur);
  }
}
