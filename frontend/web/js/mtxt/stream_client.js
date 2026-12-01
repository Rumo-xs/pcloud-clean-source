/**
 * stream_client.ts — `frontend/web/js/mtxt/stream_client.js` 的 TypeScript 源（唯一事实源）。
 *
 * 编译产物原地覆盖 `frontend/web/js/mtxt/stream_client.js`（子目录映射：outDir=../frontend/web/js，
 * rootDir=ts ⇒ `ts/mtxt/stream_client.ts` → `js/mtxt/stream_client.js`，不扁平化）。
 *
 * 出口：`window.StreamClient`（`stream_dialog.js` 依赖其 6 方法）。
 * 外部全局：`io`（运行期由 `_loadSocketIo()` 动态注入 `<script>` 提供）。
 *   ⚠️ 源码 L49 以**裸标识符** `io(...)` 调用 ⇒ globals.d.ts 需登记顶层 `var io`；
 *      同时 `if (window.io)` 探测 ⇒ 需 `Window.io`。两种形态缺一不可。
 *
 * 迁移策略（token 级等价优先）：
 *  - 仅给局部变量/形参加最小 `any` 类型标注，**不改逻辑顺序、不改 `window.X` 名字**。
 *  - `new Promise(function(resolve, reject){...})` 里 `resolve()` 无参调用触发 TS2794：
 *    收口方式为 `new Promise<any>(function(resolve: any, reject: any){...})`。
 *    ⚠️ 形参上的 `: any` 会被 tsc **从产物中擦除**，故产物仍是 `new Promise(function(resolve, reject)`，
 *       与基线 token 级一致；同时 `resolve: any` 使 `script.onload = resolve;` 保持**裸赋值原样**，
 *       无需 `function(){resolve();}` 包装 ⇒ 产物 token 与基线完全相等（实测 808/808）。
 *  - 禁用 `new Promise<void>`：虽同样擦除类型，但会令 `script.onload = resolve` 报 TS2322
 *    （resolve 形参 `void` 与 DOM handler 的 `Event` 不兼容），从而迫使改 body，破坏 token 等价。
 */
(function () {
    'use strict';
    var _socket = null;
    var _connected = false;
    var _reconnectTimer = null;
    var _listeners = {
        segment: [],
        done: [],
        error: [],
        started: [],
        stopped: [],
        connected: [],
        disconnected: []
    };
    /**
     * 获取 WS 服务地址。
     * 固定端口 5001，使用当前页面主机名。
     */
    function _getWsUrl() {
        var host = window.location.hostname || '127.0.0.1';
        var port = 5001;
        return 'ws://' + host + ':' + port;
    }
    /**
     * 连接 WS 服务。
     */
    function connect() {
        if (_socket && _socket.connected) {
            return Promise.resolve();
        }
        return new Promise(function (resolve, reject) {
            try {
                // 动态加载 socket.io 客户端
                _loadSocketIo().then(function () {
                    var url = _getWsUrl();
                    _socket = io(url, {
                        transports: ['websocket'],
                        reconnection: true,
                        reconnectionDelay: 1000,
                        reconnectionAttempts: 5,
                        timeout: 5000,
                    });
                    _socket.on('connect', function () {
                        _connected = true;
                        _notify('connected');
                        resolve();
                    });
                    _socket.on('disconnect', function () {
                        _connected = false;
                        _notify('disconnected');
                    });
                    _socket.on('stream_started', function (data) {
                        _notify('started', data);
                    });
                    _socket.on('stream_segment', function (data) {
                        _notify('segment', data);
                    });
                    _socket.on('stream_done', function (data) {
                        _notify('done', data);
                    });
                    _socket.on('stream_stopped', function (data) {
                        _notify('stopped', data);
                    });
                    _socket.on('stream_error', function (data) {
                        _notify('error', data);
                    });
                    _socket.on('connect_error', function (err) {
                        _connected = false;
                        _notify('error', { error: 'WS 连接失败: ' + (err.message || err) });
                        reject(err);
                    });
                }).catch(reject);
            }
            catch (e) {
                reject(e);
            }
        });
    }
    /**
     * 动态加载 socket.io 客户端库。
     */
    function _loadSocketIo() {
        return new Promise(function (resolve, reject) {
            if (window.io) {
                resolve();
                return;
            }
            var script = document.createElement('script');
            // 从主服务加载 socket.io 客户端（flask_socketio 自带）
            script.src = 'https://cdn.jsdelivr.net/npm/socket.io@4.7.5/client-dist/socket.io.min.js';
            script.onload = resolve;
            script.onerror = function () {
                // 回退到本地路径（若主服务暴露了 /socket.io/socket.io.js）
                var local = document.createElement('script');
                local.src = window.location.protocol + '//' + window.location.hostname + ':5001/socket.io/socket.io.js';
                local.onload = resolve;
                local.onerror = function () {
                    reject(new Error('无法加载 socket.io 客户端'));
                };
                document.head.appendChild(local);
            };
            document.head.appendChild(script);
        });
    }
    /**
     * 开始流式识别。
     * @param {Object} params - {audio_path, start_ms, end_ms, engine, language, username}
     */
    function startStream(params) {
        if (!_socket || !_socket.connected) {
            _notify('error', { error: 'WS 未连接' });
            return;
        }
        _socket.emit('stream_start', params);
    }
    /**
     * 停止流式识别。
     * @param {string} sessionId - 会话 ID
     */
    function stopStream(sessionId) {
        if (!_socket || !_socket.connected)
            return;
        _socket.emit('stream_stop', { session_id: sessionId });
    }
    /**
     * 查询会话状态。
     */
    function getStatus(sessionId) {
        if (!_socket || !_socket.connected)
            return;
        _socket.emit('stream_status', { session_id: sessionId });
    }
    /**
     * 注册事件监听器。
     * @param {string} event - segment/done/error/started/stopped/connected/disconnected
     * @param {Function} cb - 回调函数
     */
    function on(event, cb) {
        if (_listeners[event]) {
            _listeners[event].push(cb);
        }
    }
    /**
     * 触发事件监听器。
     */
    function _notify(event, data) {
        var cbs = _listeners[event] || [];
        for (var i = 0; i < cbs.length; i++) {
            try {
                cbs[i](data);
            }
            catch (e) {
                console.error('[stream_client] 监听器异常:', event, e);
            }
        }
    }
    /**
     * 断开连接。
     */
    function disconnect() {
        if (_socket) {
            _socket.disconnect();
            _socket = null;
        }
        _connected = false;
    }
    /**
     * 是否已连接。
     */
    function isConnected() {
        return _connected;
    }
    // 暴露到全局
    window.StreamClient = {
        connect: connect,
        disconnect: disconnect,
        startStream: startStream,
        stopStream: stopStream,
        getStatus: getStatus,
        on: on,
        isConnected: isConnected
    };
})();
