"""相对路径键的匹配与平移工具（文件移动/复制后迁移元数据专用）。

背景：pcloud 的「相对路径」有两种历史形态 ——
  · 多根目录时代：`@<idx>/子目录/文件名`（idx 是 allowed_paths 下标）
  · 单根目录时代：`子目录/文件名`（没有前缀）

刮削元数据、统一库存、播放进度、收藏等表/文件历史上两种形态都写过。
移动文件时若只按一种形态匹配，另一半记录会被静默遗留在旧路径上 ——
表现为「文件移动了，但卡片标题/海报/进度全部丢失」，且不会有任何报错。

因此本模块提供「变体对」与「前缀平移」，供各域迁移代码统一调用，避免各写一份。

本模块无 Flask / 无 sqlite 依赖，纯字符串处理。
"""
import os


def split_prefix(rel_path):
    """拆成 (前缀, 去掉前缀的相对路径)。

    前缀形如 '@0'（根目录本身）或 '@0'（后接子路径）；无前缀时返回 ('', rel_path)。
    `@0` 这种「只有前缀、指向根本身」的形态，裸路径部分为空串。
    """
    if not rel_path or not rel_path.startswith('@'):
        return '', rel_path or ''
    if '/' in rel_path:
        head, rest = rel_path.split('/', 1)
        return head, rest
    return rel_path, ''


def path_key_pairs(old_rel, new_rel):
    """生成 [(旧键前缀, 新键前缀)] 的变体对（带 `@<idx>/` 与裸路径两种形态）。

    只有在旧、新**都**带前缀时才补充裸形态，避免把 `@0/a.mp4` 的裸变体
    `a.mp4` 误映射到无前缀的新路径上（跨根时裸路径其实指向另一个根）。
    """
    old_rel = (old_rel or '').replace('\\', '/')
    new_rel = (new_rel or '').replace('\\', '/')
    pairs = [(old_rel, new_rel)]
    _, old_bare = split_prefix(old_rel)
    _, new_bare = split_prefix(new_rel)
    if old_bare and new_bare and (old_bare, new_bare) != (old_rel, new_rel):
        pairs.append((old_bare, new_bare))
    return pairs


def matching_prefix(rel, old, is_dir):
    """rel 是否等于 old（文件）或以 old/ 开头（目录）。返回命中的前缀长度，未命中为 -1。"""
    if not rel or not old:
        return -1
    rel = rel.replace('\\', '/')
    if rel == old:
        return len(old)
    if is_dir and rel.startswith(old.rstrip('/') + '/'):
        return len(old.rstrip('/'))
    return -1


def shift_key(rel, old, new, is_dir):
    """把 rel 从 old 前缀平移到 new 前缀；不匹配返回 None。"""
    hit = matching_prefix(rel, old, is_dir)
    if hit < 0:
        return None
    tail = rel.replace('\\', '/')[hit:]
    return new.rstrip('/') + tail if tail else new.rstrip('/')


def shift_any(rel, pairs, is_dir):
    """按变体对列表依次尝试平移，返回 (旧前缀, 新键) 或 (None, None)。"""
    for old, new in pairs:
        shifted = shift_key(rel, old, new, is_dir)
        if shifted is not None and shifted != rel:
            return old, shifted
    return None, None


def rel_join(dest_rel, name):
    """目标目录 rel + 文件名 → 新 rel（保持 '@<idx>/' 前缀形态）。"""
    dest_rel = (dest_rel or '').replace('\\', '/').rstrip('/')
    if not dest_rel:
        return name
    return dest_rel + '/' + name


def root_label_from_abs(abs_path, fallback=''):
    """由绝对根路径取「根标签」（目录名），与 video_files.root 的既有取值一致。"""
    if not abs_path:
        return fallback
    base = os.path.basename(os.path.abspath(abs_path).rstrip(os.sep))
    return base or fallback
