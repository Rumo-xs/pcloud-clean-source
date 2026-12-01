# 日志&错误系统与资源调度器集成指南

## 一、在 web_main.py 中注册中间件

在 `create_app()` 函数中，Blueprint注册之后添加：

```python
from src.base.logger.trace_middleware import TraceMiddleware
from src.base.logger.error_handler import ErrorHandlerMiddleware

def create_app():
    app = Flask(__name__)
    ...
    # 注册链路追踪（必须在 error_handler 之前）
    TraceMiddleware(app)
    
    # 注册统一异常处理
    ErrorHandlerMiddleware(app)
    ...
```

## 二、替换旧的日志初始化

将 web_main.py 中原有的 logging 配置替换为：

```python
from src.base.logger.structured_logger import ensure_initialized, set_log_level
import logging

# 初始化结构化日志系统（会同时输出文本+JSON）
ensure_initialized()

# 如需调整日志级别（可在管理后台动态调用）
# set_log_level(logging.DEBUG)
```

原有代码可删除或注释：
```python
# 删除以下代码：
# logging.basicConfig(...)
# file_handler = RotatingFileHandler(...)
```

## 三、替换内存 access_log

在 `admin_api.py` 中，将原有的 `access_log` 列表替换为持久化访问日志：

```python
# 旧代码（删除）
# access_log = []

# 新代码
from src.base.logger.access_logger import access_logger

# 记录访问日志（在需要的地方调用）
access_logger.record(
    username=username,
    action='保存配置',
    ip=request.remote_addr,
    status='success',
    extra={'config_changed': list(data.keys())}
)
```

## 四、API层使用统一异常

在 API 路由中，使用新的异常处理方式：

```python
from src.base.logger.error_handler import api_error, api_validate, success_response

@admin_bp.route('/config', methods=['POST'])
def config():
    # 参数校验（自动返回标准错误格式）
    api_validate(request.is_json, 'BAD_REQUEST', '需要JSON格式')
    
    data = request.get_json()
    api_validate('key' in data, 'PARAM_REQUIRED', '缺少key参数')
    
    # 业务逻辑...
    
    # 返回标准成功响应
    return jsonify(success_response(message='配置已保存'))
```

## 五、业务模块使用资源调度器

在字幕管理器、HLS管理器等耗时任务模块中：

```python
from src.control.monitor.resource_scheduler import resource_scheduler, TaskPriority, TaskType

# 申请资源
token = resource_scheduler.acquire(
    task_type=TaskType.SUBTITLE.value,
    priority=TaskPriority.NORMAL.value,
    cpu_percent=40,
    gpu_vram_mb=1024,
    memory_mb=2048,
    timeout_sec=300
)

if not token:
    self.log("资源不足，任务排队中")
    return

try:
    # 执行业务逻辑
    self._do_work()
finally:
    resource_scheduler.release(token)
```

## 六、前端获取 trace_id

所有API响应都会包含 `X-Request-ID` 头，前端可读取用于问题排查：

```javascript
fetch('/api/admin/config').then(r => {
    console.log('trace_id:', r.headers.get('X-Request-ID'));
    console.log('耗时:', r.headers.get('X-Response-Time'));
});
```

前端发送请求时也可携带 trace_id 以支持分布式追踪：

```javascript
fetch('/api/admin/config', {
    headers: {
        'X-Request-ID': generateUUID()  // 或复用上一次的trace_id
    }
});
```
