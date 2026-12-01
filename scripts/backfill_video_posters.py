"""批量回填：为清单里"无海报"的视频按 40 秒规则生成海报并建立索引。

日常无需手动执行——视频库页检测到无海报卡片会自动触发截帧
（frontend/web/js/video_frames_thumbnail.js → POST /api/video/frames_thumbnail）。
本脚本用于首次铺量、或批量删过海报之后的补齐。

只处理文件真实存在且可解码的条目；不可解码的会被记入失败记忆（不会反复重试）。
用法（项目根目录下）：python scripts/backfill_video_posters.py [用户名] [并发数]
"""
import os, sys, time, sqlite3, threading
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.getcwd())

from backend.entry.web_main import create_app
from backend.api.video.services.scanner import _find_actual_file
from backend.api.video.services.thumbnail import ensure_auto_poster, poster_targets, is_known_failure
from src.base.paths import JOIN_USER_DATA_DIR

USER = sys.argv[1] if len(sys.argv) > 1 else '<USER>'
WORKERS = int(sys.argv[2]) if len(sys.argv) > 2 else 3

UNI_DB = os.path.join(JOIN_USER_DATA_DIR, USER, 'unified_inventory', 'unified_inventory.db')

app = create_app()
um = app.config.get('USER_MANAGER')
user = um.get_user_info(USER)

c = sqlite3.connect(UNI_DB)
c.row_factory = sqlite3.Row
rows = c.execute("""SELECT rel_path,name FROM unified_files WHERE domain='video'
                    AND (thumbnail_url IS NULL OR thumbnail_url=''
                         OR thumbnail_url LIKE '%default_video%')""").fetchall()
c.close()
print('待处理（无海报）: %d 条' % len(rows))

stat = {'gen': 0, 'skip_missing': 0, 'skip_broken': 0, 'skip_has': 0, 'fail': 0}
lock = threading.Lock()
t0 = time.time()


def work(r):
    rp = r['rel_path']
    try:
        real = _find_actual_file(user, rp)
        if not real or not os.path.isfile(real):
            with lock:
                stat['skip_missing'] += 1
            return
        p, _u = poster_targets(real, USER)
        if p and os.path.isfile(p):
            with lock:
                stat['skip_has'] += 1
            ensure_auto_poster(real, USER, rp)      # 补写索引
            return
        if is_known_failure(real):
            with lock:
                stat['skip_broken'] += 1
            return
        url = ensure_auto_poster(real, USER, rp)
        with lock:
            if url:
                stat['gen'] += 1
                if stat['gen'] % 10 == 0:
                    print('  已生成 %d 个… (%.0fs)' % (stat['gen'], time.time() - t0))
            elif is_known_failure(real):
                stat['skip_broken'] += 1
            else:
                stat['fail'] += 1
    except Exception as e:
        with lock:
            stat['fail'] += 1
        print('  ERR %s: %s' % (os.path.basename(rp)[:40], e))


with ThreadPoolExecutor(max_workers=WORKERS) as ex:
    list(ex.map(work, rows))

print()
print('完成，耗时 %.1fs' % (time.time() - t0))
print('  新生成海报      : %d' % stat['gen'])
print('  已有海报(补索引): %d' % stat['skip_has'])
print('  文件不存在(跳过): %d' % stat['skip_missing'])
print('  不可解码(跳过)  : %d' % stat['skip_broken'])
print('  其他失败        : %d' % stat['fail'])

c = sqlite3.connect(UNI_DB)
left = c.execute("""SELECT COUNT(*) FROM unified_files WHERE domain='video'
                    AND (thumbnail_url IS NULL OR thumbnail_url=''
                         OR thumbnail_url LIKE '%default_video%')""").fetchone()[0]
print('剩余无海报: %d' % left)
c.close()
