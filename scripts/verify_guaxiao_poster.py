"""验证刮削海报候选目录探测：旧逻辑会 404 的记录，新逻辑是否 200。

用法（项目根目录下）：python scripts/verify_guaxiao_poster.py [用户名]
（用户名目前在脚本内硬编码为 <USER>，改库前先改 USE_USER 变量）


对比口径：
  旧逻辑 = 只在「截断+哈希」目录里找 {safe_base}_poster.*
  新逻辑 = find_metadata_asset 候选探测（截断式优先、旧未截断式兜底）
"""
import os
import sys
import logging
from urllib.parse import quote

sys.path.insert(0, os.getcwd())
logging.disable(logging.INFO)

from backend.entry.web_main import create_app
from src.base.paths import (
    JOIN_USER_DATA_DIR, sanitize_metadata_base, find_metadata_asset,
)

POSTER_EXTS = ('.jpg', '.jpeg', '.png', '.webp')
MDIR = os.path.join(JOIN_USER_DATA_DIR, '<USER>', 'video_Metadata')

ok_all = True


def t(name, cond, note=''):
    global ok_all
    print(('  [PASS] ' if cond else '  [FAIL] ') + name + ('  ' + note if note else ''))
    if not cond:
        ok_all = False


def old_find(base):
    """精确复刻改前的 get_poster 前半段（只查截断式目录）。"""
    sb = sanitize_metadata_base(base)
    d = os.path.join(MDIR, sb)
    if not os.path.isdir(d):
        return None
    try:
        for fn in os.listdir(d):
            if fn.startswith(f'{sb}_poster.') and fn.lower().endswith(POSTER_EXTS):
                return os.path.join(d, fn)
    except OSError:
        pass
    return None


app = create_app()
cli = app.test_client()
with cli.session_transaction() as s:
    s['username'] = '<USER>'
    s['csrf_token'] = 't'

with app.test_request_context('/'):
    import sqlite3
    import json
    from src.base.paths import user_video_metadata_db
    _conn = sqlite3.connect(user_video_metadata_db('<USER>'))
    records = {}
    for _k, _d in _conn.execute('SELECT key, data FROM guaxiao_videos'):
        try:
            _obj = json.loads(_d.decode('utf-8') if isinstance(_d, (bytes, bytearray)) else _d)
        except Exception:
            _obj = {}
        records[_k] = _obj if isinstance(_obj, dict) else {}
    _conn.close()

print('刮削记录总数:', len(records))

rescued = []      # 旧逻辑 404、新逻辑真能救回的
still_missing = []  # 确实没有任何海报文件的
both_ok = 0

for vid_id, info in records.items():
    name = (info or {}).get('name') or vid_id
    base = os.path.splitext(name)[0]
    if not base:
        continue
    old = old_find(base)
    new = find_metadata_asset('<USER>', base, '_poster.', POSTER_EXTS)
    if old:
        both_ok += 1
    elif new:
        rescued.append((vid_id, name, new))
    else:
        still_missing.append((vid_id, name))

print('旧逻辑已能命中:', both_ok)
print('★ 旧逻辑 404 但磁盘有海报（本次修复对象）:', len(rescued))
print('磁盘确实无海报:', len(still_missing))
print()

print('=== 1. 修复对象逐个实测接口 ===')
fail = []
for vid_id, name, path in rescued:
    r = cli.get('/api/guaxiao/poster/' + quote(vid_id, safe='/'))
    code = r.status_code
    body = r.get_data()
    is_jpeg = body[:2] == b'\xff\xd8'
    tag = 'OK ' if (code == 200 and is_jpeg) else 'BAD'
    if code != 200 or not is_jpeg:
        fail.append((vid_id, code, len(body)))
    print('  [%s] %-3s %7d bytes  %s' % (tag, code, len(body), name[:44]))
t('全部返回 200 且为 JPEG', not fail, ('失败 %d 个: %s' % (len(fail), fail[:3])) if fail else '')
if rescued:
    t('至少救回一条（修复生效）', True, '共 %d 条' % len(rescued))
else:
    t('存在可救回记录', False, 'rescued 为空，样本不足')

print()
print('=== 2. 磁盘确实无海报的仍应 404（不能假阳性）===')
r404 = []
for vid_id, name in still_missing[:40]:
    r = cli.get('/api/guaxiao/poster/' + quote(vid_id, safe='/'))
    r404.append(r.status_code)
t('无海报记录返回 404（抽查 %d 条）' % len(r404),
  all(c == 404 for c in r404), '状态码分布 ' + str(sorted(set(r404))))

print()
print('=== 3. 边界：候选函数本身 ===')
t('sanitize 截断式与全名式不同（本例 51 字）',
  sanitize_metadata_base('x' * 51) != 'x' * 51, sanitize_metadata_base('x' * 51))
t('短名不做截断', sanitize_metadata_base('abc') == 'abc')
t('不存在的名字返回空串', find_metadata_asset('<USER>', '__不存在__' * 3, '_poster.', POSTER_EXTS) == '')

print()
print('全部通过' if ok_all else '存在失败项')
sys.exit(0 if ok_all else 1)
