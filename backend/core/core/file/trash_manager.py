import os
import json
import time
import shutil
import threading
import logging

logger = logging.getLogger(__name__)

# 🔴 不要在模块顶层 `from src.core.file.tree_search import ...`：
# 本模块是 `backend/core/core/file/__init__.py` 的第 2 个导入项，而 `src` 包用
# `__path__ = [backend/core]` 把 `src.core.file` 指回**同一个目录**。顶层导入会让
# 包初始化重新进入 `__init__.py` → `TrashManager` 尚未定义 → ImportError。
# 源码模式偶发能过（导入顺序不同），但 Cython 打包产物（pyd）里必炸。
# 因此：用到时再导入（见 get_trash_size）。

class TrashManager:
    """文件回收站管理器"""
    
    def __init__(self, trash_dir='.trash'):
        self.trash_dir = os.path.abspath(trash_dir)
        self.meta_file = os.path.join(self.trash_dir, 'trash_meta.json')
        os.makedirs(self.trash_dir, exist_ok=True)
        self._lock = threading.Lock()
        self._load_meta()
    
    def _load_meta(self):
        if os.path.exists(self.meta_file):
            try:
                with open(self.meta_file, 'r', encoding='utf-8') as f:
                    self.meta = json.load(f)
            except (json.JSONDecodeError, OSError) as e:
                logger.warning("加载回收站元数据失败: %s", e)
                self.meta = {}
        else:
            self.meta = {}
    
    def _save_meta(self):
        with open(self.meta_file, 'w', encoding='utf-8') as f:
            json.dump(self.meta, f, ensure_ascii=False, indent=2)
    
    def move_to_trash(self, file_path, original_path=None, original_real_path=None, owner=None):
        """将文件移入回收站。

        original_path      —— 给用户看的原位置（可能是 `@0/foo` 这类虚拟路径）
        original_real_path —— 磁盘上的真实路径，恢复时必须用它
        （早前只存虚拟路径，restore 里 os.path.isdir 判断失败 → 文件被丢到 CWD）
        owner              —— 删除者用户名。普通用户现在也能删除（文件页写权限含
                              upload），回收站是全局目录，必须记owner才能实现
                              「只看得到/只恢复得了自己删的东西」。
        """
        with self._lock:
            if not os.path.exists(file_path):
                return False, "文件不存在"
            
            trash_id = str(int(time.time() * 1000)) + '_' + os.path.basename(file_path)
            trash_path = os.path.join(self.trash_dir, trash_id)
            
            shutil.move(file_path, trash_path)
            
            self.meta[trash_id] = {
                'original_path': original_path or file_path,
                'original_real_path': original_real_path or file_path,
                'filename': os.path.basename(file_path),
                'deleted_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                'deleted_timestamp': time.time(),
                'size': os.path.getsize(trash_path) if os.path.isfile(trash_path) else 0,
                'trash_path': trash_path,
                'owner': owner or ''
            }
            self._save_meta()
            return True, trash_id
    
    def restore(self, trash_id, resolve_path=None, fallback_dir=None):
        """从回收站恢复文件。

        resolve_path: 可选，把 `original_path`（可能是 `@0/foo` 这类虚拟路径）解析成磁盘路径。
        旧记录没有 original_real_path，只靠它才能回到原位 —— 否则会落到 CWD。
        """
        with self._lock:
            if trash_id not in self.meta:
                return False, "回收站记录不存在"
            
            item = self.meta[trash_id]
            trash_path = item['trash_path']
            
            if not os.path.exists(trash_path):
                return False, "回收站文件已不存在"
            
            # 恢复路径：优先用真实路径（original_real_path）；
            # 旧记录只有虚拟路径时，交给调用方解析（否则 os.path.isdir 必然失败 → 落到 CWD）
            restore_path = item.get('original_real_path') or item['original_path']
            if not item.get('original_real_path') and resolve_path and not os.path.isabs(restore_path):
                try:
                    resolved = resolve_path(restore_path)
                    if resolved:
                        restore_path = resolved
                except Exception:
                    pass
            restore_dir = os.path.dirname(restore_path)
            if not os.path.isdir(restore_dir):
                restore_path = os.path.join(os.getcwd(), item['filename'])
                restore_dir = os.path.dirname(restore_path)
            
            # 如果目标已存在，添加后缀
            if os.path.exists(restore_path):
                name, ext = os.path.splitext(item['filename'])
                restore_path = os.path.join(restore_dir, f"{name}_恢复{ext}")
            
            shutil.move(trash_path, restore_path)
            del self.meta[trash_id]
            self._save_meta()
            return True, restore_path
    
    def delete_permanently(self, trash_id):
        """永久删除回收站中的文件"""
        with self._lock:
            if trash_id not in self.meta:
                return False, "回收站记录不存在"
            
            item = self.meta[trash_id]
            trash_path = item['trash_path']
            
            if os.path.exists(trash_path):
                if os.path.isdir(trash_path):
                    shutil.rmtree(trash_path)
                else:
                    os.remove(trash_path)
            
            del self.meta[trash_id]
            self._save_meta()
            return True
    
    def list_trash(self):
        """列出回收站中的所有文件"""
        # 清理超过 30 天的过期文件
        now = time.time()
        expired = [tid for tid, item in self.meta.items() 
                   if now - item['deleted_timestamp'] > 30 * 24 * 3600]
        for tid in expired:
            item = self.meta[tid]
            if os.path.exists(item['trash_path']):
                if os.path.isdir(item['trash_path']):
                    shutil.rmtree(item['trash_path'])
                else:
                    os.remove(item['trash_path'])
            del self.meta[tid]
        if expired:
            self._save_meta()
        
        # trash_id 是 meta 的 key（也是回收站里的目录名），接口必须带出去 ——
        # 前端恢复/彻底删除都要用它定位，早前只回 value 导致前端拿不到 id。
        return [dict(item, trash_id=tid) for tid, item in self.meta.items()]
    
    def clear_trash(self):
        """清空回收站"""
        with self._lock:
            for item in self.meta.values():
                trash_path = item['trash_path']
                if os.path.exists(trash_path):
                    if os.path.isdir(trash_path):
                        shutil.rmtree(trash_path)
                    else:
                        os.remove(trash_path)
            self.meta.clear()
            self._save_meta()
    
    def get_trash_size(self):
        """获取回收站总大小（目录大小统计统一委托 tree_search）"""
        # 延迟导入：见文件头注释（顶层导入会与本包的 __init__ 形成循环导入）
        from backend.core.core.file.tree_search import search_tree

        total = 0
        for item in self.meta.values():
            trash_path = item['trash_path']
            if os.path.exists(trash_path):
                if os.path.isdir(trash_path):
                    items = search_tree([(trash_path, '')], '', timeout=30.0, max_results=10 ** 9)
                    total += sum(it.get('size', 0) for it in items)
                else:
                    total += os.path.getsize(trash_path)
        return total
