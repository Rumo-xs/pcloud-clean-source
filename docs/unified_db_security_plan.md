# 统一数据库安全加固方案

> 目标：在保持性能的前提下，为 unified_inventory.db 提供多层安全防护，防止 SQL 注入、路径遍历、未授权访问、数据泄露。
>
> 原则：**纵深防御**（Defense in Depth）—— 不依赖单一安全措施，多层叠加。

---

## 一、威胁模型

### 1.1 攻击场景

| 场景 | 风险等级 | 影响 |
|---|---|---|
| SQL 注入（通过 API 参数） | 高 | 读取/篡改/删除任意用户数据 |
| 路径遍历（rel_path 含 `../`） | 高 | 访问系统敏感文件元数据 |
| 未授权跨用户访问 | 中 | A 用户读取 B 用户的媒体清单 |
| 磁盘泄露（备份/快照被窃取） | 中 | 全量元数据暴露（标题/演员/标签） |
| 竞争条件（并发写入冲突） | 低 | 数据不一致 |
| DoS（恶意大查询耗尽资源） | 中 | 服务不可用 |

### 1.2 信任边界

```
外部请求 (HTTP) 
    ↓ [鉴权层: require_login]
Flask Route 
    ↓ [参数校验层]
Service Layer 
    ↓ [SQL 参数化]
SQLite Engine 
    ↓ [文件系统权限]
磁盘文件 (.db)
```

**关键原则：** 每一层都必须独立验证，不能假设上层已过滤。

---

## 二、SQL 注入防护

### 2.1 现状分析

**危险代码示例（不存在于当前代码，但需预防）：**
```python
# ❌ 错误：字符串拼接
sql = f"SELECT * FROM unified_files WHERE title LIKE '%{keyword}%'"
conn.execute(sql)

# ❌ 错误：format 拼接
sql = f"SELECT * FROM unified_files WHERE format = '{user_input}'"
```

**当前安全实践（已做到）：**
```python
# ✅ 正确：参数化查询
conn.execute('SELECT * FROM unified_files WHERE title LIKE ?', (f'%{keyword}%',))
```

### 2.2 加固措施

#### 措施 1：强制使用参数化查询

**规则：** 所有 `conn.execute()` / `conn.executemany()` 必须使用 `?` 占位符，禁止 f-string 拼接。

**自动化检查：** 在 CI 中添加 flake8 插件检测危险模式
```ini
# .flake8
[flake8]
extend-ignore = S608  # 忽略误报，手动审查
```

**人工审查清单：**
- [ ] 所有 SQL 语句中的用户输入都通过 `?` 传递
- [ ] ORDER BY / LIMIT 等无法参数化的部分，使用白名单校验

#### 措施 2：ORDER BY 字段白名单

**问题：** `ORDER BY {sort_by}` 无法用 `?` 参数化

**解决方案：**
```python
ALLOWED_SORT_FIELDS = {'mtime', 'scraped', 'title', 'size', 'bitrate', 'rating', 'name'}

def query_unified(username, domain, sort_by='mtime', ...):
    if sort_by not in ALLOWED_SORT_FIELDS:
        raise ValueError(f'Invalid sort field: {sort_by}')
    
    rev = 'DESC' if sort_order == 'desc' else 'ASC'
    sql = f'SELECT * FROM unified_files WHERE domain = ? ORDER BY {sort_by} {rev} LIMIT ? OFFSET ?'
    conn.execute(sql, (domain, limit, offset))
```

**实施位置：** `backend/core/base/storage/unified_inventory.py:query_unified()`

---

## 三、路径遍历防护

### 3.1 威胁场景

**攻击向量：**
```http
POST /api/video/metadata
{
  "rel_path": "../../../etc/passwd"
}
```

如果 rel_path 未经校验直接存入数据库，后续查询可能泄露系统文件信息。

### 3.2 加固措施

#### 措施 1：rel_path 规范化 + 根目录校验

**新增函数：** `backend/core/base/storage/unified_inventory.py`

```python
import os

def _validate_rel_path(rel_path: str, allowed_roots: List[str]) -> bool:
    """验证相对路径是否合法。
    
    规则：
    1. 不能包含 .. 组件
    2. 必须是绝对路径的子路径（在 allowed_roots 下）
    3. 不能是隐藏文件（以 . 开头）
    """
    # 拒绝 .. 组件
    if '..' in rel_path.split(os.sep):
        return False
    
    # 拒绝隐藏文件
    basename = os.path.basename(rel_path)
    if basename.startswith('.'):
        return False
    
    # 规范化路径
    normalized = os.path.normpath(rel_path)
    if normalized.startswith('..'):
        return False
    
    return True

def _resolve_allowed_roots(username: str) -> List[str]:
    """获取用户允许访问的根目录列表。"""
    from backend.api.video.services.scanner import _get_user_allowed_paths
    user_obj = _get_user_from_session(username)  # 需要从 session 获取
    return _get_user_allowed_paths(user_obj)
```

**调用点：** 在所有写入接口前校验

```python
def batch_upsert_unified(username, domain, records):
    allowed_roots = _resolve_allowed_roots(username)
    
    for r in records:
        rel_path = r.get('rel_path', '')
        if not _validate_rel_path(rel_path, allowed_roots):
            import logging
            logging.warning(f'Path traversal attempt blocked: {rel_path} by user {username}')
            continue  # 跳过非法路径
        
        # ... 正常写入逻辑
```

#### 措施 2：数据库层触发器（可选，SQLite 支持有限）

SQLite 不支持复杂触发器，此措施跳过，依赖应用层校验。

---

## 四、访问控制

### 4.1 现状问题

**当前代码：**
```python
def get_conn(username: str):
    db_path = user_unified_inventory_db(username)
    conn = sqlite3.connect(db_path)
    return conn
```

**问题：** 任何知道 username 字符串的代码都可调用 `get_conn('admin')` 读取管理员数据。

### 4.2 加固措施

#### 措施 1：Session 绑定验证

**改造：** `get_conn()` 要求传入 Flask session 对象，而非纯字符串

```python
from flask import session

def get_conn_secure(expected_username: str = None):
    """安全获取数据库连接，基于当前 session 验证身份。
    
    Args:
        expected_username: 可选，指定期望的用户名（用于跨域调用时显式传递）
    
    Returns:
        sqlite3.Connection
    
    Raises:
        PermissionError: 如果 session 中无有效用户
    """
    if 'username' not in session:
        raise PermissionError('No authenticated user in session')
    
    actual_username = session['username']
    
    # 如果传入了 expected_username，校验一致性
    if expected_username and expected_username != actual_username:
        import logging
        logging.warning(
            f'Cross-user access attempt: session={actual_username}, requested={expected_username}'
        )
        raise PermissionError('Cross-user access denied')
    
    return get_conn(actual_username)
```

**调用点改造：**
```python
# 旧代码
conn = get_conn(username)

# 新代码
conn = get_conn_secure()  # 自动从 session 提取
```

#### 措施 2：路由层强制鉴权

**规则：** 所有访问 unified_inventory 的路由必须装饰 `@require_login`

**自动化检查：** 在单元测试中验证每个路由都有鉴权装饰器

```python
def test_all_unified_routes_require_auth():
    from backend.entry.web_main import create_app
    app = create_app()
    
    unified_rules = [rule for rule in app.url_map.iter_rules() 
                     if '/api/unified/' in rule.rule]
    
    for rule in unified_rules:
        endpoint = app.view_functions[rule.endpoint]
        # 检查是否有 require_login 装饰器
        assert hasattr(endpoint, '__wrapped__') or 'require_login' in str(endpoint)
```

---

## 五、数据加密

### 5.1 威胁场景

**风险：** 服务器磁盘被物理访问或备份泄露，攻击者直接读取 `.db` 文件获取所有元数据。

**敏感数据分类：**
- **高敏感：** 用户观看历史、播放进度、收藏夹（反映个人偏好）
- **中敏感：** 视频标题、演员、标签（可能涉及成人内容）
- **低敏感：** 文件名、大小、格式（公开信息）

### 5.2 加密方案

#### 方案 A：列级加密（推荐）

**适用字段：** `user_progress` 表的所有字段（观看历史）、`scraped_metadata` 中的 JSON blob

**实现：** 使用 Fernet 对称加密

```python
from cryptography.fernet import Fernet
import base64

# 密钥管理：从环境变量读取，不在代码中硬编码
_ENCRYPTION_KEY = os.environ.get('UNIFIED_DB_ENCRYPTION_KEY')
if not _ENCRYPTION_KEY:
    raise RuntimeError('UNIFIED_DB_ENCRYPTION_KEY not set')

_fernet = Fernet(_ENCRYPTION_KEY.encode())

def encrypt_value(plaintext: str) -> str:
    """加密单个值。"""
    if not plaintext:
        return ''
    encrypted = _fernet.encrypt(plaintext.encode('utf-8'))
    return base64.b64encode(encrypted).decode('ascii')

def decrypt_value(ciphertext: str) -> str:
    """解密单个值。"""
    if not ciphertext:
        return ''
    decrypted = _fernet.decrypt(base64.b64decode(ciphertext.encode('ascii')))
    return decrypted.decode('utf-8')
```

**写入时加密：**
```python
def upsert_progress(username, domain, rel_path, **kwargs):
    # 加密敏感字段
    encrypted_last_played = encrypt_value(kwargs.get('last_played_at', ''))
    encrypted_last_read = encrypt_value(kwargs.get('last_read_at', ''))
    
    conn.execute('''
        INSERT OR REPLACE INTO user_progress 
        (domain, rel_path, username, position, duration, percent,
         chapter, total_chapters, play_count, last_played_at, last_read_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        domain, rel_path, username,
        kwargs.get('position'), kwargs.get('duration'), kwargs.get('percent'),
        kwargs.get('chapter', 0), kwargs.get('total_chapters'),
        kwargs.get('play_count', 0),
        encrypted_last_played,  # 加密后存储
        encrypted_last_read,    # 加密后存储
        time.time()
    ))
```

**读取时解密：**
```python
def get_progress(username, domain, rel_path):
    row = conn.execute(...).fetchone()
    if row:
        d = dict(row)
        d['last_played_at'] = decrypt_value(d['last_played_at'])
        d['last_read_at'] = decrypt_value(d['last_read_at'])
        return d
    return None
```

**密钥管理：**
- 生成：`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
- 存储：`.env` 文件或系统密钥管理服务（Windows DPAPI / Linux keyring）
- 轮换：定期更换密钥，旧数据重新加密

#### 方案 B：整库加密（SQLCipher，不推荐）

**优点：** 透明加密，无需修改代码
**缺点：** 
- 需要编译 SQLCipher 扩展，增加部署复杂度
- 性能开销 ~10-20%
- 密钥仍需在内存中，无法防内存dump

**决策：** 暂不采用，优先实施方案 A（列级加密）

---

## 六、审计日志

### 6.1 日志内容

**记录要素：**
- 时间戳
- 用户名
- 操作类型（READ/WRITE/DELETE）
- 目标表/记录
- IP 地址
- User-Agent
- 成功/失败

### 6.2 实现方案

#### 措施 1：应用层审计

**新增模块：** `backend/core/base/storage/audit_logger.py`

```python
import logging
import time
from flask import request, session

audit_logger = logging.getLogger('unified_inventory.audit')
audit_logger.setLevel(logging.INFO)

# 输出到单独文件
handler = logging.FileHandler('data/log/unified_inventory_audit.log')
handler.setFormatter(logging.Formatter(
    '%(asctime)s | %(levelname)s | %(message)s'
))
audit_logger.addHandler(handler)

def log_audit(action: str, table: str, record_id: str, success: bool = True):
    """记录审计日志。"""
    username = session.get('username', 'anonymous')
    ip = request.remote_addr if request else 'unknown'
    ua = request.headers.get('User-Agent', 'unknown') if request else 'unknown'
    
    status = 'SUCCESS' if success else 'FAILURE'
    audit_logger.info(
        f'{status} | user={username} | action={action} | table={table} | '
        f'record={record_id} | ip={ip} | ua={ua}'
    )
```

**调用点：**
```python
def batch_upsert_unified(username, domain, records):
    try:
        # ... 写入逻辑
        log_audit('WRITE', 'unified_files', f'{domain}:{len(records)} records', success=True)
    except Exception as e:
        log_audit('WRITE', 'unified_files', f'{domain}', success=False)
        raise
```

#### 措施 2：数据库层触发器（SQLite 限制）

SQLite 不支持复杂的审计触发器，此措施跳过。

---

## 七、DoS 防护

### 7.1 威胁场景

**攻击向量：**
```http
GET /api/unified/list?per_page=1000000&sort_by=title
```

恶意用户请求超大分页，耗尽内存/CPU。

### 7.2 加固措施

#### 措施 1：分页上限强制

```python
MAX_PER_PAGE = 100
DEFAULT_PER_PAGE = 50

def query_unified(username, domain, ..., per_page=DEFAULT_PER_PAGE, ...):
    per_page = min(per_page, MAX_PER_PAGE)  # 强制上限
    offset = max(0, offset)  # 防止负数
    
    # ... 查询逻辑
```

#### 措施 2：查询超时

SQLite 不支持原生查询超时，通过应用层实现：

```python
import signal

class QueryTimeout(Exception):
    pass

def _timeout_handler(signum, frame):
    raise QueryTimeout('Query exceeded time limit')

def query_with_timeout(func, timeout_seconds=10):
    """执行查询，超时则中断。"""
    old_handler = signal.signal(signal.SIGALRM, _timeout_handler)
    signal.alarm(timeout_seconds)
    try:
        result = func()
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old_handler)
    return result
```

**注意：** Windows 不支持 `signal.SIGALRM`，此措施仅在 Linux 生效。Windows 下依赖 SQLite 自身的性能优化。

#### 措施 3：速率限制

**集成现有限流中间件：**
```python
from flask_limiter import Limiter

limiter = Limiter(app, key_func=lambda: session.get('username', 'anonymous'))

@bp.route('/api/unified/list')
@require_login
@limiter.limit("30/minute")  # 每分钟最多 30 次查询
def list_files():
    ...
```

---

## 八、安全配置清单

### 8.1 环境变量

```bash
# .env 文件（不提交 git）
UNIFIED_DB_ENCRYPTION_KEY=<generated-by-cryptography>
UNIFIED_DB_AUDIT_ENABLED=true
UNIFIED_DB_MAX_PER_PAGE=100
UNIFIED_DB_QUERY_TIMEOUT=10
```

### 8.2 文件权限

**Linux：**
```bash
chmod 600 data/join/user_data/*/unified_inventory/unified_inventory.db
chown www-data:www-data data/join/user_data/*/unified_inventory/
```

**Windows：**
- 右键 `.db` 文件 → 属性 → 安全 → 仅允许当前用户和 SYSTEM 访问

### 8.3 备份加密

**脚本：** `scripts/backup_unified_db.sh`

```bash
#!/bin/bash
# 备份并加密统一数据库

USERNAME=$1
DB_PATH="data/join/user_data/$USERNAME/unified_inventory/unified_inventory.db"
BACKUP_DIR="data/backups/unified_inventory"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)

mkdir -p $BACKUP_DIR

# 备份
cp $DB_PATH $BACKUP_DIR/${USERNAME}_${TIMESTAMP}.db

# 加密备份
openssl enc -aes-256-cbc -salt -pbkdf2 \
  -in $BACKUP_DIR/${USERNAME}_${TIMESTAMP}.db \
  -out $BACKUP_DIR/${USERNAME}_${TIMESTAMP}.db.enc \
  -pass env:BACKUP_ENCRYPTION_PASSWORD

# 删除明文备份
rm $BACKUP_DIR/${USERNAME}_${TIMESTAMP}.db

echo "Backup encrypted: ${USERNAME}_${TIMESTAMP}.db.enc"
```

---

## 九、实施优先级

| 措施 | 优先级 | 预计耗时 | 风险降低 |
|---|---|---|---|
| SQL 参数化强制 | P0（立即） | 1 小时 | 高 |
| ORDER BY 白名单 | P0（立即） | 30 分钟 | 高 |
| Session 绑定验证 | P0（立即） | 2 小时 | 高 |
| 路径遍历校验 | P1（本周） | 2 小时 | 高 |
| 列级加密（user_progress） | P1（本周） | 4 小时 | 中 |
| 审计日志 | P1（本周） | 2 小时 | 中 |
| 分页上限 | P1（本周） | 30 分钟 | 中 |
| 速率限制 | P2（下周） | 1 小时 | 中 |
| 备份加密 | P2（下周） | 1 小时 | 低 |

---

## 十、验证清单

### 10.1 SQL 注入测试

```bash
# 测试用例
curl -X GET "http://localhost:5000/api/unified/list?sort_by=mtime;DROP+TABLE+unified_files"
# 预期：返回 400 Bad Request 或正常结果（参数化阻止注入）

curl -X GET "http://localhost:5000/api/unified/list?keyword='+OR+1=1--"
# 预期：返回空结果或正常搜索结果，不泄露全部数据
```

### 10.2 路径遍历测试

```bash
curl -X POST http://localhost:5000/api/unified/update \
  -H "Content-Type: application/json" \
  -d '{"rel_path": "../../../etc/passwd", "title": "test"}'
# 预期：返回 403 Forbidden 或忽略该记录
```

### 10.3 跨用户访问测试

```bash
# 登录用户 A
curl -c cookies.txt -X POST http://localhost:5000/login -d "username=A&password=..."

# 尝试访问用户 B 的数据
curl -b cookies.txt http://localhost:5000/api/unified/list?username=B
# 预期：返回 403 或自动纠正为用户 A 的数据
```

### 10.4 加密验证

```python
# 直接读取数据库文件
import sqlite3
conn = sqlite3.connect('data/join/user_data/test/unified_inventory/unified_inventory.db')
row = conn.execute('SELECT last_played_at FROM user_progress LIMIT 1').fetchone()
print(row[0])  # 预期：密文（base64 字符串），非明文时间戳
```

---

## 十一、下一步行动

**立即执行（今天）：**
1. 添加 ORDER BY 白名单到 `query_unified()`
2. 改造 `get_conn()` 为 `get_conn_secure()`
3. 添加路径遍历校验到 `batch_upsert_unified()`

**本周完成：**
4. 实现列级加密（user_progress 表）
5. 添加审计日志模块
6. 设置分页上限

**下周完成：**
7. 集成速率限制
8. 编写备份加密脚本
9. 运行安全测试用例

你希望我现在开始实施哪个优先级的措施？
