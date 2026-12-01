# 统一文件库存双写方案设计文档

> 目标：在保持旧库（video_metadata.db / book_metadata.db / btdata.ab）为唯一事实源的前提下，同步写入新库（unified_inventory.db），实现零停机迁移。
>
> 原则：**双写失败不阻断主流程**，所有异常吞掉并记录日志，确保生产环境稳定性。

---

## 一、视频域双写方案

### 1.1 写入点识别

视频域的写入集中在两个函数：

| 函数 | 文件 | 调用频率 | 作用 |
|---|---|---|---|
| `upsert_video_files()` | `backend/api/guaxiao/services/store.py:209` | 每次扫描后批量写入 | 将 scan_user_videos 生成的 records 批量 INSERT OR REPLACE 到 video_files 表 |
| `refresh_inventory_record()` | `backend/api/guaxiao/services/store.py:346` | 单个视频刮削完成后 | 更新单条记录的元数据字段 |

**关键调用链：**
```
web_main.py (启动时) → binary_meta_scan() [后台线程]
    ↓
video_inventory.py:scan_user_videos() [全量扫描]
    ↓
guaxiao_store.py:upsert_video_files() [批量写入旧库]
    ↓
[需要在此处插入双写逻辑]
```

### 1.2 双写改造点

#### 改造点 A：`upsert_video_files()` 末尾插入双写

**位置：** `backend/api/guaxiao/services/store.py:209`，在 `conn.commit()` 之后、`finally` 之前

**改造代码：**
```python
def upsert_video_files(username, records):
    """批量写入视频文件清单（整批 INSERT OR REPLACE）。records 为 dict 列表。"""
    username = _resolve_username(username)
    db_path = _db_path(username)
    conn = _get_conn(db_path)
    try:
        # ... 现有代码：构建 SQL + executemany + commit ...
        conn.executemany(sql, rows)
        conn.commit()

        # ========== 双写到统一库存 ==========
        try:
            from backend.core.base.storage import unified_inventory as ui
            # 转换格式：video_files 记录 → unified_files 格式
            unified_records = []
            for r in records:
                unified_records.append({
                    'rel_path': r.get('rel_path', ''),
                    'root': r.get('root', ''),
                    'name': r.get('name', ''),
                    'size': int(r.get('size', 0) or 0),
                    'mtime': float(r.get('mtime', 0) or 0),
                    'format': os.path.splitext(r.get('rel_path', ''))[1].lstrip('.').lower(),
                    'title': r.get('title', ''),
                    'author': r.get('author', ''),
                    'actors': r.get('actors', ''),
                    'code': r.get('code', ''),
                    'year': r.get('year', ''),
                    'rating': float(r.get('rating', 0) or 0),
                    'tags': r.get('tags', ''),  # JSON 字符串
                    'idx': r.get('idx'),
                    'scraped': int(r.get('scraped', 0) or 0),
                    'bitrate': int(r.get('bitrate', 0) or 0),
                    'codec': r.get('codec', ''),
                    'poster_url': r.get('poster_url', ''),
                    'thumbnail_url': r.get('thumbnail_url', ''),
                    'subtitle_url': r.get('subtitle_url', ''),
                    'subtitle_available': int(r.get('subtitle_available', 0) or 0),
                    'dynamic': r.get('dynamic', ''),
                    'dynamics': r.get('dynamics', ''),
                    'actor_images': r.get('actor_images', ''),
                })
            ui.batch_upsert_unified(username, 'video', unified_records)
        except Exception as e:
            # 双写失败不影响主流程，仅记录日志
            import logging
            logging.getLogger(__name__).warning(
                f'Unified inventory dual-write failed for user {username}: {e}'
            )
        # ========== 双写结束 ==========

    finally:
        conn.close()
```

**风险评估：**
- **风险等级：低**
- 双写逻辑在 try/except 中，失败不会中断主流程
- 导入语句延迟加载（在函数内部 import），避免循环依赖
- 格式转换简单直接，无复杂逻辑

**回滚策略：**
- 注释掉双写代码块即可恢复纯旧库模式
- 或通过配置开关控制：`if app.config.get('ENABLE_UNIFIED_DUAL_WRITE'):`

---

#### 改造点 B：`refresh_inventory_record()` 末尾插入双写

**位置：** `backend/api/guaxiao/services/store.py:346`，在 `conn.execute(...)` 之后

**改造代码：**
```python
def refresh_inventory_record(username, rel_path, updates):
    """刷新单条视频清单记录（刮削完成后调用）。updates 为要更新的字段 dict。"""
    # ... 现有代码：UPDATE video_files SET ... WHERE rel_path = ? ...

    # ========== 双写到统一库存 ==========
    try:
        from backend.core.base.storage import unified_inventory as ui
        # 读取完整记录以获取所有字段
        full_record = _row_to_dict(conn.execute(
            'SELECT * FROM video_files WHERE rel_path = ?', (rel_path,)
        ).fetchone())
        
        # 转换为 unified_files 格式
        unified_record = {
            'rel_path': full_record['rel_path'],
            'root': full_record.get('root', ''),
            'name': full_record.get('name', ''),
            # ... 其他字段映射（同上）...
        }
        # 应用 updates
        unified_record.update(updates)
        
        ui.batch_upsert_unified(username, 'video', [unified_record])
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(
            f'Unified inventory single-record dual-write failed: {e}'
        )
    # ========== 双写结束 ==========
```

**风险评估：**
- **风险等级：低**
- 单条记录写入，性能影响可忽略
- 同样在 try/except 中保护

---

### 1.3 转码元数据继承改造

**当前逻辑：** `backend/core/core/task/transcode_metadata.py:_update_guaxiao_metadata()`
- 直接在 guaxiao SQLite 中查找旧记录 → 复制字段 → 删除旧 key → 插入新 key
- 同时迁移 data/meta/{basename}.json 文件

**改造方案：** 改为读写统一库存

#### 改造点 C：`_update_guaxiao_metadata()` 改为操作 unified_inventory

**位置：** `backend/core/core/task/transcode_metadata.py`

**改造后的伪代码：**
```python
def _update_guaxiao_metadata(job):
    """转码完成后更新元数据（从旧路径指向新路径，保留用户编辑字段）。"""
    from backend.core.base.storage import unified_inventory as ui
    
    old_path = job.video_path      # 原始绝对路径
    new_path = job.output_path     # 转码后绝对路径
    
    # 确定用户名（从 job 或路径推断）
    username = _find_owner_username(old_path, new_path)
    
    # 计算相对路径（与 video_list 一致的去前缀逻辑）
    old_rel = _abs_to_rel(old_path, username)
    new_rel = _abs_to_rel(new_path, username)
    
    # 1. 从统一库存读取旧记录
    old_records = ui.query_unified(username, 'video', filters={'title_like': os.path.basename(old_path)}, limit=100)
    old_record = None
    for r in old_records:
        if r['rel_path'] == old_rel:
            old_record = r
            break
    
    if not old_record:
        logging.warning(f'Old record not found for {old_rel}')
        return
    
    # 2. 构建新记录（复制所有字段，更新技术字段）
    import time
    new_record = dict(old_record)
    new_record['rel_path'] = new_rel
    new_record['name'] = os.path.basename(new_path)
    new_record['updated_at'] = time.time()
    
    # 重新探测技术字段
    from backend.api.video.services.metadata import get_video_metadata
    meta = get_video_metadata(new_path)
    if meta:
        new_record['format'] = os.path.splitext(new_path)[1].lstrip('.').lower()
        new_record['size'] = meta.get('size', 0)
        new_record['bitrate'] = meta.get('bitrate', 0)
        new_record['duration'] = meta.get('duration', 0)
        new_record['codec'] = meta.get('codec', '')
        new_record['resolution'] = meta.get('resolution', '')
    
    # 3. 写入新记录，删除旧记录
    ui.batch_upsert_unified(username, 'video', [new_record])
    ui.delete_file(username, 'video', old_rel)
    
    # 4. 兼容旧库：仍然执行原有的 guaxiao store 更新（双写期）
    _update_guaxiao_store_legacy(job)  # 保留原函数逻辑
    
    # 5. 迁移 meta JSON（保持不变）
    _migrate_meta_json(old_path, new_path)
```

**风险评估：**
- **风险等级：中**
- 转码是核心功能，任何改动都需谨慎
- 需要同时维护新旧两套逻辑（双写期），增加复杂度
- 建议先在测试环境充分验证后再上生产

**回滚策略：**
- 保留原 `_update_guaxiao_metadata()` 逻辑，通过配置开关选择使用新逻辑还是旧逻辑
- 如果新逻辑出现问题，立即切回旧逻辑，统一库存的数据不一致可通过下次扫描修复

---

## 二、书籍域双写方案

### 2.1 写入点识别

书籍域的写入集中在：

| 函数 | 文件 | 调用频率 | 作用 |
|---|---|---|---|
| `_do_scan_books()` | `backend/api/books/services/meta_service.py` | 手动触发扫描或定时任务 | 扫描书籍目录，批量插入/更新 books 表 |
| `upsert_downloaded_book()` | `backend/api/plugin/plugins/waiwu_books_store.py` | 外站书下载完成后 | 插入单条书记录 |

### 2.2 双写改造点

#### 改造点 D：`_do_scan_books()` 末尾插入双写

**位置：** `backend/api/books/services/meta_service.py`，在批量 INSERT/UPDATE 之后

**改造代码：**
```python
def _do_scan_books(username, allowed_paths):
    """扫描书籍目录并落库。"""
    # ... 现有代码：walk 目录 + 构建 records + executemany ...
    
    # ========== 双写到统一库存 ==========
    try:
        from backend.core.base.storage import unified_inventory as ui
        unified_records = []
        for r in records:  # records 是书籍记录列表
            unified_records.append({
                'rel_path': r.get('path', ''),
                'name': r.get('filename', ''),
                'filename': r.get('filename', ''),
                'size': int(r.get('size', 0) or 0),
                'mtime': float(r.get('modified', 0) or 0),
                'format': os.path.splitext(r.get('path', ''))[1].lstrip('.').lower(),
                'title': r.get('title', ''),
                'author': r.get('author', ''),
                'protagonist': r.get('protagonist', ''),
                'description': r.get('description', ''),
                'tags': r.get('tags', ''),
                'idx': r.get('index'),
                'scraped': int(r.get('scraped', 0) or 0),
                'manual': int(r.get('manual', 0) or 0),
                'missing': int(r.get('missing', 0) or 0),
                'has_cover': int(r.get('has_cover', 0) or 0),
                'cover_path': r.get('cover_path', ''),
                'cover_url': r.get('cover_url', ''),
            })
        ui.batch_upsert_unified(username, 'book', unified_records)
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f'Book dual-write failed: {e}')
    # ========== 双写结束 ==========
```

**风险评估：**
- **风险等级：低**
- 与视频域类似，简单的字段映射 + 批量插入

---

#### 改造点 E：`upsert_downloaded_book()` 末尾插入双写

**位置：** `backend/api/plugin/plugins/waiwu_books_store.py`

**改造代码：**
```python
def upsert_downloaded_book(username, book_data):
    """外站书下载完成后插入记录。"""
    # ... 现有代码：INSERT INTO waiwu_books ...
    
    # ========== 双写到统一库存 ==========
    try:
        from backend.core.base.storage import unified_inventory as ui
        unified_record = {
            'rel_path': f"{book_data.get('root', '')}/{book_data.get('rel', '')}",
            'root': book_data.get('root', ''),
            'name': os.path.basename(book_data.get('txt_path', '') or book_data.get('epub_path', '')),
            'size': int(book_data.get('size', 0) or 0),
            'mtime': float(book_data.get('updated', 0) or 0),
            'format': 'epub' if book_data.get('epub_path') else 'txt',
            'title': book_data.get('title', ''),
            'author': book_data.get('author', ''),
            'chapters': int(book_data.get('chapters', 0) or 0),
            'cover_path': book_data.get('cover_path', ''),
            'rooted': int(book_data.get('rooted', 0) or 0),
            'txt_path': book_data.get('txt_path', ''),
            'epub_path': book_data.get('epub_path', ''),
        }
        ui.batch_upsert_unified(username, 'waiwu_book', [unified_record])
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f'Waiwu book dual-write failed: {e}')
    # ========== 双写结束 ==========
```

**风险评估：**
- **风险等级：低**

---

## 三、种子域双写方案

### 3.1 写入点识别

种子域的写入集中在：

| 函数 | 文件 | 调用频率 | 作用 |
|---|---|---|---|
| `_do_parse_all_torrents()` | `backend/api/download/services/torrent_service.py:298` | 手动触发解析 | DELETE all + 批量 INSERT torrents + files |

### 3.2 双写改造点

#### 改造点 F：`_do_parse_all_torrents()` 末尾插入双写

**位置：** `backend/api/download/services/torrent_service.py`，在批量 INSERT 之后

**改造代码：**
```python
def _do_parse_all_torrents(username, torrent_dir):
    """解析所有种子文件并落库。"""
    # ... 现有代码：DELETE FROM torrents/files + ThreadPoolExecutor 解析 + executemany ...
    
    # ========== 双写到统一库存 ==========
    try:
        from backend.core.base.storage import unified_inventory as ui
        
        # 从刚插入的 torrents/files 表读取数据（JOIN 查询）
        conn = sqlite3.connect(db_path)
        rows = conn.execute('''
            SELECT f.id, f.torrent_id, f.file_name, f.file_size, f.file_index,
                   t.torrent_path, t.torrent_name, t.total_size, t.file_count
            FROM files f
            LEFT JOIN torrents t ON f.torrent_id = t.id
        ''').fetchall()
        conn.close()
        
        unified_records = []
        for r in rows:
            rel_path = f"{r['torrent_path']}/{r['file_name']}" if r['torrent_path'] and r['file_name'] else ''
            unified_records.append({
                'rel_path': rel_path,
                'name': r['file_name'],
                'filename': r['file_name'],
                'size': int(r['file_size'] or 0),
                'mtime': float(r['parsed_at'] or 0),
                'format': 'torrent',
                'title': r['torrent_name'],
                'torrent_id': r['torrent_id'],
                'file_index': r['file_index'],
                'total_size': int(r['total_size'] or 0),
                'file_count': int(r['file_count'] or 0),
            })
        
        ui.batch_upsert_unified(username, 'torrent', unified_records)
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f'Torrent dual-write failed: {e}')
    # ========== 双写结束 ==========
```

**风险评估：**
- **风险等级：中**
- 需要在 INSERT 后立即 SELECT 刚插入的数据，增加一次数据库查询
- 但种子解析本身就很耗时（ThreadPoolExecutor），这点开销可忽略

---

## 四、前端 API 适配器设计

### 4.1 新增统一查询接口

**路由：** `backend/api/unified/routes/inventory.py`

```python
from flask import Blueprint, request, jsonify, session
from backend.api._helpers import require_login
from backend.core.base.storage import unified_inventory as ui

bp = Blueprint('unified', __name__, url_prefix='/api/unified')

@bp.route('/list')
@require_login
def list_files():
    """统一文件列表查询接口。
    
    参数：
    - domain: 域标识 (video/book/torrent/waiwu_book)，默认 video
    - keyword: 关键词搜索（匹配 title/name）
    - format: 文件格式过滤
    - codec: 编码格式过滤（仅 video）
    - scraped: 刮削状态过滤 (0/1)
    - sort_by: 排序字段 (mtime/scraped/title/size/bitrate/rating)
    - sort_order: 排序方向 (asc/desc)，默认 desc
    - page: 页码，默认 1
    - per_page: 每页数量，默认 50
    """
    username = session['username']
    domain = request.args.get('domain', 'video')
    keyword = request.args.get('keyword', '')
    format_filter = request.args.get('format', '')
    codec = request.args.get('codec', '')
    scraped = request.args.get('scraped')
    sort_by = request.args.get('sort_by', 'mtime')
    sort_order = request.args.get('sort_order', 'desc')
    page = int(request.args.get('page', 1))
    per_page = int(request.args.get('per_page', 50))
    
    # 构建过滤条件
    filters = {}
    if format_filter:
        filters['format'] = format_filter
    if codec:
        filters['codec'] = codec
    if scraped is not None:
        filters['scraped'] = int(scraped)
    if keyword:
        filters['title_like'] = keyword
    
    # 查询
    offset = (page - 1) * per_page
    rows = ui.query_unified(
        username=username,
        domain=domain,
        filters=filters,
        sort_by=sort_by,
        limit=per_page,
        offset=offset
    )
    
    total = ui.count_unified(username, domain, filters)
    
    # 适配旧接口格式（根据 domain 返回不同字段名）
    if domain == 'video':
        adapted = [{
            'name': r['name'],
            'path': r['rel_path'],  # 注意：旧接口用 path，新库用 rel_path
            'size': r['size'],
            'thumbnail': r['thumbnail_url'],
            'poster': r.get('poster_url', ''),
            'title': r['title'] or r['name'],
            'actors': r['actors'] or '',
            'code': r['code'] or '',
            'year': r['year'] or '',
            'rating': r['rating'] or 0,
            'tags': r.get('tags', []),
            'scraped': bool(r['scraped']),
            'bitrate': r.get('bitrate', 0),
            'codec': r.get('codec', ''),
            'hls_available': False,  # unified_files 暂无此字段
            'subtitle_available': bool(r.get('subtitle_available', 0)),
        } for r in rows]
    elif domain == 'book':
        adapted = [{
            'id': r.get('idx', 0),
            'path': r['rel_path'],
            'filename': r['name'],
            'title': r['title'] or r['name'],
            'author': r['author'] or '',
            'protagonist': r.get('protagonist', ''),
            'description': r.get('description', ''),
            'tags': r.get('tags', []),
            'format': r['format'],
            'size': r['size'],
            'scraped': bool(r['scraped']),
            'missing': bool(r.get('missing', 0)),
            'has_cover': bool(r.get('has_cover', 0)),
            'cover_url': r.get('cover_url', ''),
        } for r in rows]
    else:
        adapted = rows  # torrent/waiwu_book 直接返回
    
    return jsonify({
        'success': True,
        'items': adapted,
        'total': total,
        'page': page,
        'per_page': per_page,
        'total_pages': (total + per_page - 1) // per_page
    })
```

**注册路由：** 在 `backend/api/__init__.py` 中添加：
```python
MIGRATED_DOMAINS.append('unified')
DOMAIN_URL_PREFIXS['unified'] = ''  # 路由自带 /api/unified 前缀
```

### 4.2 前端调用适配

**现状：** 前端目前调用 `/api/video/list`、`/api/books/list` 等域特定接口

**过渡策略：**
1. **阶段 1（双写期）：** 前端仍调用旧接口，后端旧接口内部改查统一库存（见下文 4.3）
2. **阶段 2（读切换期）：** 前端逐步切换到 `/api/unified/list?domain=video`，灰度发布
3. **阶段 3（清理期）：** 删除旧接口，统一使用 `/api/unified/list`

### 4.3 旧接口内部改查统一库存（阶段 1 实施）

**改造点 G：`/api/video/list` 改查统一库存**

**位置：** `backend/api/video/routes/list.py:video_list()`

**改造代码：**
```python
@bp.route('/api/video/list')
@require_login
def video_list():
    """视频列表接口（改造后查统一库存）。"""
    username = session['username']
    
    # 检查是否启用统一库存查询
    if current_app.config.get('USE_UNIFIED_INVENTORY'):
        # 新路径：查统一库存
        from backend.core.base.storage import unified_inventory as ui
        
        filters = {}
        if request.args.get('format'):
            filters['format'] = request.args['format']
        if request.args.get('codec'):
            filters['codec'] = request.args['codec']
        if request.args.get('scraped'):
            filters['scraped'] = int(request.args['scraped'])
        
        sort_by = request.args.get('sort_by', 'scraped')
        sort_order = request.args.get('sort_order', 'desc')
        page = int(request.args.get('page', 1))
        per_page = int(request.args.get('per_page', 50))
        
        offset = (page - 1) * per_page
        rows = ui.query_unified(
            username=username,
            domain='video',
            filters=filters,
            sort_by=sort_by,
            limit=per_page,
            offset=offset
        )
        
        # 适配返回格式（与旧接口保持一致）
        result = []
        for r in rows:
            result.append({
                'name': r['name'],
                'path': r['rel_path'],
                'thumbnail': r['thumbnail_url'],
                'poster': r.get('poster_url', ''),
                'size': r['size'],
                'title': r['title'] or r['name'],
                'actors': r['actors'] or '未知',
                'code': r['code'] or '',
                'year': r['year'] or '',
                'rating': r['rating'] or 0,
                'tags': r.get('tags', []),
                'scraped': bool(r['scraped']),
                'bitrate': r.get('bitrate', 0),
                'codec': r.get('codec', ''),
                'subtitle_available': bool(r.get('subtitle_available', 0)),
            })
        
        total = ui.count_unified(username, 'video', filters)
        
        return jsonify({
            'success': True,
            'videos': result,
            'total': total,
            'page': page,
            'per_page': per_page
        })
    else:
        # 旧路径：查 guaxiao store（保持原有逻辑）
        return _video_list_legacy(username, request)
```

**配置开关：** 在 `config.py` 中添加：
```python
USE_UNIFIED_INVENTORY = False  # 默认关闭，双写期手动开启测试
```

**风险评估：**
- **风险等级：中**
- 通过配置开关控制，可随时切回旧逻辑
- 返回格式完全兼容，前端无需改动

---

## 五、风险评估矩阵

| 改造项 | 风险等级 | 影响范围 | 缓解措施 | 回滚难度 |
|---|---|---|---|---|
| 视频域双写（upsert_video_files） | 低 | 仅写入链路 | try/except 保护 + 日志记录 | 低（注释代码块） |
| 视频域双写（refresh_inventory_record） | 低 | 单条记录更新 | 同上 | 低 |
| 转码元数据继承改造 | 中 | 转码核心功能 | 配置开关 + 保留旧逻辑 | 中（需测试验证） |
| 书籍域双写（_do_scan_books） | 低 | 书籍扫描 | 同上 | 低 |
| 外站书双写（upsert_downloaded_book） | 低 | 外站书下载 | 同上 | 低 |
| 种子域双写（_do_parse_all_torrents） | 中 | 种子解析后查询 | 增加一次 SELECT，性能影响小 | 低 |
| 旧接口改查统一库存 | 中 | 所有视频列表请求 | 配置开关控制 | 低（切换配置） |
| 新增 /api/unified/list 接口 | 低 | 新增接口，不影响现有 | 独立路由，无依赖 | 极低 |

---

## 六、回滚策略

### 6.1 快速回滚方案

**场景 1：双写导致性能下降**
- 操作：在 `config.py` 中设置 `ENABLE_UNIFIED_DUAL_WRITE = False`
- 效果：所有双写代码块中的 `if app.config.get('ENABLE_UNIFIED_DUAL_WRITE'):` 判断失败，跳过双写
- 恢复时间：< 1 分钟（重启服务）

**场景 2：统一库存数据不一致**
- 操作：运行 `scripts/migrate_to_unified.py --username <user>` 重新迁移
- 效果：清空该用户的统一库存，从旧库重新全量迁移
- 恢复时间：取决于数据量（752 视频 ~13秒，137K 书籍 ~13秒）

**场景 3：转码元数据继承出错**
- 操作：在 `config.py` 中设置 `USE_UNIFIED_INVENTORY_FOR_TRANSCODE = False`
- 效果：转码逻辑切回旧的 guaxiao store 更新
- 恢复时间：< 1 分钟（重启服务）

**场景 4：旧接口改查统一库存后前端报错**
- 操作：在 `config.py` 中设置 `USE_UNIFIED_INVENTORY = False`
- 效果：`/api/video/list` 等接口切回旧逻辑
- 恢复时间：< 1 分钟（重启服务）

### 6.2 数据修复工具

如果统一库存出现数据不一致（漏写/错写），提供以下修复工具：

1. **单用户重新迁移：**
   ```bash
   python scripts/migrate_to_unified.py --username <user>
   ```

2. **单域清空重建：**
   ```python
   from backend.core.base.storage import unified_inventory as ui
   ui.clear_domain(username, 'video')  # 清空视频域
   # 然后触发扫描重建
   from backend.api.video.services.video_inventory import scan_user_videos
   scan_user_videos(username, user_obj)
   ```

3. **单条记录修复：**
   ```python
   ui.delete_file(username, 'video', rel_path)  # 删除错误记录
   # 然后触发单条刷新
   from backend.api.guaxiao.services.store import refresh_inventory_record
   refresh_inventory_record(username, rel_path, updates)
   ```

---

## 七、验证清单

### 7.1 视频域双写验证

- [ ] 触发视频扫描后，检查 unified_inventory.db 中 unified_files 表的 video 域记录数 = video_metadata.db 中 video_files 表行数
- [ ] 随机抽样 10 条视频，对比关键字段（title/author/actors/code/year/rating/bitrate/codec）是否一致
- [ ] 刮削单个视频后，检查对应记录的 scraped 字段是否更新为 1
- [ ] 双写失败时，日志中是否有 warning 记录，且主流程未中断

### 7.2 书籍域双写验证

- [ ] 触发书籍扫描后，检查 unified_files 表的 book 域记录数 = book_metadata.db 中 books 表行数
- [ ] 随机抽样 10 本书，对比关键字段（title/author/protagonist/tags/format/size）是否一致
- [ ] 外站书下载后，检查 waiwu_book 域是否有新记录

### 7.3 种子域双写验证

- [ ] 触发种子解析后，检查 unified_files 表的 torrent 域记录数 = btdata.ab 中 files 表行数
- [ ] 随机抽样 5 个种子文件，对比关键字段（torrent_name/file_name/file_size）是否一致

### 7.4 转码元数据继承验证

- [ ] 转码一个视频后，检查旧记录是否删除，新记录是否存在
- [ ] 新记录的 title/author/actors/poster/tags 等用户编辑字段是否与旧记录一致
- [ ] 新记录的 format/codec/bitrate/duration 等技术字段是否已更新
- [ ] data/meta/{basename}.json 文件是否已迁移

### 7.5 前端兼容性验证

- [ ] `/api/video/list` 在 `USE_UNIFIED_INVENTORY=True` 时返回格式与旧接口完全一致
- [ ] 前端视频列表页正常显示（标题/封面/标签/刮削状态）
- [ ] 转码任务页的"选择视频"弹窗正常打开，列表加载速度无明显下降
- [ ] 书籍管理页正常显示书籍列表
- [ ] 种子管理页正常显示种子列表

### 7.6 性能验证

- [ ] 双写开启后，视频扫描耗时增加不超过 10%
- [ ] 双写开启后，书籍扫描耗时增加不超过 10%
- [ ] `/api/video/list` 改查统一库存后，响应时间与旧接口相比无明显差异（±20% 以内）

---

## 八、实施时间表

| 阶段 | 任务 | 预计耗时 | 负责人 |
|---|---|---|---|
| 准备阶段 | Schema 设计评审 | 已完成 | - |
|  | 编写迁移脚本 + 验证脚本 | 已完成 | - |
|  | 测试环境全流程演练 | 已完成 | - |
| 双写期 | 视频域双写改造 | 2 小时 | AI Agent |
|  | 书籍域双写改造 | 1 小时 | AI Agent |
|  | 种子域双写改造 | 1 小时 | AI Agent |
|  | 转码元数据继承改造 | 3 小时 | AI Agent |
|  | 配置开关 + 日志监控 | 1 小时 | AI Agent |
|  | 单元测试 + 集成测试 | 4 小时 | AI Agent |
| 读切换期 | 新增 /api/unified/list 接口 | 2 小时 | AI Agent |
|  | 旧接口内部改查统一库存 | 3 小时 | AI Agent |
|  | 前端灰度切换（10% 用户） | 1 天 | 人工 |
|  | 监控错误率/延迟 | 3 天 | 人工 |
|  | 全量切换 | 1 天 | 人工 |
| 清理期 | 停止双写，只写新库 | 1 小时 | AI Agent |
|  | 备份旧库到 _legacy_backup | 30 分钟 | AI Agent |
|  | 删除旧库文件 | 30 分钟 | AI Agent |
|  | 监控稳定性 | 2 周 | 人工 |

**总计：** 双写期 ~12 小时开发 + 测试，读切换期 ~1 周灰度，清理期 ~1 天

---

## 九、注意事项

1. **双写失败绝不阻断主流程**：所有双写代码必须在 try/except 中，异常仅记录日志
2. **配置开关必须存在**：每个改造点都要有独立的配置开关，支持快速回滚
3. **日志必须详细**：双写失败时要记录用户名、域、记录数、异常信息，便于排查
4. **数据一致性靠重迁保证**：如果发现不一致，不要手动修复，直接运行迁移脚本重建
5. **前端无感知过渡**：阶段 1 和阶段 2 的目标都是让前端无需改动代码，通过后端适配实现平滑过渡
6. **测试环境充分验证**：所有改造必须先在测试环境（_test_migration 用户）验证通过后才能上生产
7. **监控告警必须到位**：双写失败率、统一库存查询延迟、转码成功率等关键指标必须有监控告警

---

## 十、下一步行动

1. **立即执行：** 开始实施视频域双写（改造点 A + B）
2. **验证通过后：** 继续书籍域、种子域双写
3. **全部双写完成后：** 实施转码元数据继承改造
4. **稳定运行 1 周后：** 开始读切换期（新增 /api/unified/list 接口）
5. **灰度验证通过后：** 全量切换，进入清理期

**决策点：** 在每个阶段结束后，评估稳定性和性能影响，决定是否继续下一阶段。如果发现问题，立即回滚并修复。
