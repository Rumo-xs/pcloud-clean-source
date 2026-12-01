"""通用文件扫描器：一次 walk 目录，识别所有文件类型并提取元数据。

设计目标：
1. 替代多次独立扫描（video_scan + book_scan + ...），提升性能
2. 根据 MIME 类型自动分类文件到对应 domain
3. 提取通用属性（size/mtime/format）+ 类型专属元数据
4. 模块化设计，新增文件类型只需添加 MIME 映射 + 元数据提取逻辑
5. **集成内置 tree_search 高效检索引擎**（scandir DFS + 正则剪枝 + 线程池分片）

使用示例：
    from backend.core.core.file.universal_scanner import scan_universal
    
    records = scan_universal(username, allowed_paths=['/path/to/media'])
    # records 是 dict 列表，每个 dict 包含 rel_path/name/size/mtime/format/domain/type_specific_meta
"""
import os
import json
import time
from typing import List, Dict, Optional

# 文件扩展名到 domain 的映射（fallback，优先使用 MIME 检测）
EXT_TO_DOMAIN = {
    # 视频
    '.mp4': 'video', '.mkv': 'video', '.avi': 'video', '.mov': 'video',
    '.flv': 'video', '.wmv': 'video', '.webm': 'video', '.m4v': 'video',
    '.ts': 'video', '.mpeg': 'video', '.mpg': 'video', '.3gp': 'video',
    '.f4v': 'video', '.m2ts': 'video', '.mts': 'video',
    
    # 音频
    '.mp3': 'audio', '.flac': 'audio', '.wav': 'audio', '.aac': 'audio',
    '.ogg': 'audio', '.wma': 'audio', '.m4a': 'audio', '.opus': 'audio',
    '.ape': 'audio', '.aiff': 'audio',
    
    # 书籍
    '.epub': 'book', '.txt': 'book', '.mobi': 'book', '.azw3': 'book',
    '.fb2': 'book', '.chm': 'book',
    
    # 图片
    '.jpg': 'image', '.jpeg': 'image', '.png': 'image', '.gif': 'image',
    '.bmp': 'image', '.webp': 'image', '.svg': 'image', '.tiff': 'image',
    '.tif': 'image', '.ico': 'image', '.heic': 'image', '.heif': 'image',
    '.raw': 'image', '.cr2': 'image', '.nef': 'image', '.arw': 'image',
    
    # 漫画
    '.cbz': 'comic', '.cbr': 'comic', '.cbt': 'comic', '.cb7': 'comic',
    
    # 种子
    '.torrent': 'torrent',
    
    # 字幕
    '.srt': 'subtitle', '.ass': 'subtitle', '.ssa': 'subtitle', '.vtt': 'subtitle',
    
    # 办公文档
    '.pdf': 'document',
    '.doc': 'document', '.docx': 'document',
    '.xls': 'document', '.xlsx': 'document',
    '.ppt': 'document', '.pptx': 'document',
    '.odt': 'document', '.ods': 'document', '.odp': 'document',
    '.rtf': 'document', '.tex': 'document',
    
    # 有声小说（mtxt 元数据文件）
    '.mtxt': 'audio',
}

# 支持的格式集合
SUPPORTED_EXTS = set(EXT_TO_DOMAIN.keys())


def _detect_domain_from_ext(file_path: str) -> Optional[str]:
    """根据文件扩展名检测 domain。"""
    ext = os.path.splitext(file_path)[1].lower()
    return EXT_TO_DOMAIN.get(ext)


def _extract_video_meta(full_path: str) -> Optional[Dict]:
    """提取视频专属元数据。"""
    try:
        from backend.core.core.media.metadata import get_video_metadata
        meta = get_video_metadata(full_path)
        if not meta:
            return None
        
        return {
            'fps': meta.get('fps'),
            'vcodec': meta.get('codec'),
            'acodec': meta.get('audio_codec'),
            'duration': meta.get('duration'),
            'resolution': meta.get('resolution'),
            'bitrate': meta.get('bitrate'),
            'width': meta.get('width'),
            'height': meta.get('height'),
        }
    except Exception:
        return None


def _extract_audio_meta(full_path: str) -> Optional[Dict]:
    """提取音频专属元数据。"""
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(full_path)
        if not audio or not audio.info:
            return None
        
        return {
            'duration': audio.info.length,
            'sample_rate': getattr(audio.info, 'sample_rate', None),
            'channels': getattr(audio.info, 'channels', None),
            'bitrate': getattr(audio.info, 'bitrate', None),
            'bit_depth': getattr(audio.info, 'bits_per_sample', None),
            'codec': type(audio).__name__.lower(),
        }
    except ImportError:
        # mutagen 未安装，跳过
        return None
    except Exception:
        return None


def _extract_image_meta(full_path: str) -> Optional[Dict]:
    """提取图片专属元数据。"""
    try:
        from PIL import Image
        with Image.open(full_path) as img:
            meta = {
                'width': img.width,
                'height': img.height,
                'mode': img.mode,
                'format': img.format,
            }
            
            # 尝试提取 EXIF 信息
            try:
                exif = img._getexif()
                if exif:
                    from PIL.ExifTags import TAGS
                    exif_dict = {}
                    for tag_id, value in exif.items():
                        tag_name = TAGS.get(tag_id, tag_id)
                        # 只保留关键 EXIF 字段
                        if tag_name in ['DateTimeOriginal', 'DateTime', 'Make', 'Model', 
                                       'ISOSpeedRatings', 'FNumber', 'ExposureTime', 'FocalLength']:
                            exif_dict[tag_name] = str(value) if not isinstance(value, str) else value
                    
                    if exif_dict:
                        meta['exif'] = exif_dict
            except Exception:
                pass  # EXIF 提取失败不影响基础元数据
            
            return meta
    except ImportError:
        # PIL 未安装，跳过
        return None
    except Exception:
        return None


def _extract_document_meta(full_path: str) -> Optional[Dict]:
    """提取办公文档专属元数据。
    
    支持格式：
    - PDF: 使用 PyPDF2/pymupdf 提取页数、标题、作者
    - Word (.docx): 使用 python-docx 提取页数/字数、作者
    - Excel (.xlsx): 使用 openpyxl 提取工作表数量、行列数
    - PowerPoint (.pptx): 使用 python-pptx 提取幻灯片数量
    """
    ext = os.path.splitext(full_path)[1].lower()
    
    # PDF 文档
    if ext == '.pdf':
        try:
            import PyPDF2
            with open(full_path, 'rb') as f:
                reader = PyPDF2.PdfReader(f)
                meta = {
                    'page_count': len(reader.pages),
                }
                
                # 提取文档信息
                if reader.metadata:
                    info = reader.metadata
                    if info.title:
                        meta['title'] = info.title
                    if info.author:
                        meta['author'] = info.author
                    if info.creation_date:
                        meta['created_at'] = str(info.creation_date)
                
                return meta
        except ImportError:
            # PyPDF2 未安装，尝试 pymupdf
            try:
                import fitz  # PyMuPDF
                doc = fitz.open(full_path)
                meta = {'page_count': len(doc)}
                if doc.metadata:
                    if doc.metadata.get('title'):
                        meta['title'] = doc.metadata['title']
                    if doc.metadata.get('author'):
                        meta['author'] = doc.metadata['author']
                doc.close()
                return meta
            except ImportError:
                return None
            except Exception:
                return None
        except Exception:
            return None
    
    # Word 文档 (.docx)
    elif ext in ('.docx',):
        try:
            from docx import Document
            doc = Document(full_path)
            
            # 统计段落数和字数
            para_count = len(doc.paragraphs)
            word_count = sum(len(p.text.split()) for p in doc.paragraphs if p.text.strip())
            
            # 提取核心属性
            core_props = doc.core_properties
            meta = {
                'paragraph_count': para_count,
                'word_count': word_count,
            }
            if core_props.author:
                meta['author'] = core_props.author
            if core_props.created:
                meta['created_at'] = str(core_props.created)
            if core_props.modified:
                meta['modified_at'] = str(core_props.modified)
            
            return meta
        except ImportError:
            return None
        except Exception:
            return None
    
    # Excel 文档 (.xlsx)
    elif ext in ('.xlsx', '.xls'):
        try:
            from openpyxl import load_workbook
            wb = load_workbook(full_path, read_only=True, data_only=True)
            
            sheet_count = len(wb.sheetnames)
            total_rows = 0
            total_cols = 0
            
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                if ws.max_row:
                    total_rows += ws.max_row
                if ws.max_column:
                    total_cols = max(total_cols, ws.max_column)
            
            wb.close()
            
            meta = {
                'sheet_count': sheet_count,
                'total_rows': total_rows,
                'max_columns': total_cols,
            }
            
            # 提取文档属性
            if wb.properties:
                props = wb.properties
                if props.creator:
                    meta['author'] = props.creator
                if props.created:
                    meta['created_at'] = str(props.created)
            
            return meta
        except ImportError:
            return None
        except Exception:
            return None
    
    # PowerPoint 文档 (.pptx)
    elif ext in ('.pptx', '.ppt'):
        try:
            from pptx import Presentation
            prs = Presentation(full_path)
            
            slide_count = len(prs.slides)
            
            meta = {'slide_count': slide_count}
            
            # 提取文档属性
            core_props = prs.core_properties
            if core_props.author:
                meta['author'] = core_props.author
            if core_props.created:
                meta['created_at'] = str(core_props.created)
            
            return meta
        except ImportError:
            return None
        except Exception:
            return None
    
    return None


_META_EXTRACTORS = {
    'video': _extract_video_meta,
    'audio': _extract_audio_meta,
    'image': _extract_image_meta,
    'document': _extract_document_meta,
    # book/comic/subtitle 暂不实现专属提取，依赖刮削器
}


def scan_file(full_path: str, base_path: str) -> Optional[Dict]:
    """扫描单个文件，返回元数据记录。
    
    Args:
        full_path: 文件绝对路径
        base_path: 根目录（用于计算相对路径）
    
    Returns:
        dict 包含 rel_path/name/size/mtime/format/domain/type_specific_meta
        如果不支持该文件类型，返回 None
    """
    # 检查扩展名
    ext = os.path.splitext(full_path)[1].lower()
    if ext not in SUPPORTED_EXTS:
        return None
    
    # 基础属性
    try:
        stat = os.stat(full_path)
    except OSError:
        return None
    
    rel_path = os.path.relpath(full_path, base_path).replace('\\', '/')
    name = os.path.basename(full_path)
    
    # 检测 domain
    domain = _detect_domain_from_ext(full_path)
    if not domain:
        return None
    
    # 提取类型专属元数据
    extractor = _META_EXTRACTORS.get(domain)
    type_specific_meta = None
    if extractor:
        meta = extractor(full_path)
        if meta:
            type_specific_meta = meta
    
    return {
        'rel_path': rel_path,
        'name': name,
        'filename': name,
        'size': stat.st_size,
        'mtime': stat.st_mtime,
        'format': ext.lstrip('.'),
        'domain': domain,
        'type_specific_meta': type_specific_meta,  # dict 或 None
        # 通用字段初始化为空
        'title': '',
        'author': '',
        'scraped': 0,
    }


def scan_universal(username: str, allowed_paths: List[str]) -> List[Dict]:
    """扫描用户允许路径中的所有支持文件。
    
    **使用内置 tree_search 高效检索引擎**（scandir DFS + 正则剪枝 + 线程池分片），
    替代旧版 os.walk() 串行遍历，大幅提升大目录扫描性能。
    
    Args:
        username: 用户名
        allowed_paths: 允许扫描的根目录列表
    
    Returns:
        元数据记录列表，每个 dict 包含完整的 unified_files 字段
    """
    from backend.core.core.file.tree_search import search_tree
    
    # 构造 search_bases：[(abs_dir, prefix), ...]
    search_bases = []
    for idx, base in enumerate(allowed_paths):
        abs_base = os.path.abspath(base)
        if not os.path.isdir(abs_base):
            continue
        prefix = f'@{idx}/' if len(allowed_paths) > 1 else ''
        search_bases.append((abs_base, prefix))
    
    if not search_bases:
        return []
    
    # 使用 tree_search 快速定位所有支持的文件类型
    # 将 SUPPORTED_EXTS 转为 tuple 供 DirEntry.endswith 使用
    exts_tuple = tuple(SUPPORTED_EXTS)
    
    records = []
    try:
        # 调用 tree_search：无关键词、递归扫描、超时 60 秒、最多 100000 条结果
        file_entries = search_tree(
            search_bases=search_bases,
            keyword='',  # 空关键词 = 全量收集
            exts=exts_tuple,
            dirs=False,
            timeout=60.0,
            max_results=100000,
            recursive=True,
        )
        
        # 将 tree_search 返回的结果转换为统一库存格式
        for entry in file_entries:
            # 解析 '@i/rel_path' 前缀
            path = entry['path']
            if path.startswith('@') and '/' in path:
                idx_str, rel_path = path.split('/', 1)
                idx = int(idx_str[1:])
                base_dir = search_bases[idx][0]
            else:
                rel_path = path
                base_dir = search_bases[0][0]
            
            full_path = os.path.join(base_dir, rel_path)
            
            # 检测 domain
            domain = _detect_domain_from_ext(full_path)
            if not domain:
                continue
            
            # 提取类型专属元数据
            extractor = _META_EXTRACTORS.get(domain)
            type_specific_meta = None
            if extractor:
                meta = extractor(full_path)
                if meta:
                    type_specific_meta = meta
            
            record = {
                'rel_path': rel_path.replace('\\', '/'),
                'name': entry['name'],
                'filename': entry['name'],
                'size': entry['size'],
                'mtime': entry['modified'],
                'format': os.path.splitext(entry['name'])[1].lower().lstrip('.'),
                'domain': domain,
                'type_specific_meta': type_specific_meta,
                'title': '',
                'author': '',
                'scraped': 0,
            }
            records.append(record)
    
    except Exception as e:
        # tree_search 失败时降级为旧版 os.walk
        import logging
        _log = logging.getLogger('universal_scanner')
        _log.warning(f"tree_search 失败，降级为 os.walk: {e}", exc_info=True)
        records = _scan_fallback(username, allowed_paths)
    
    return records


def _scan_fallback(username: str, allowed_paths: List[str]) -> List[Dict]:
    """备用扫描方案：当 tree_search 不可用时使用 os.walk。"""
    records = []
    
    for base_path in allowed_paths:
        if not os.path.isdir(base_path):
            continue
        
        for root, dirs, files in os.walk(base_path):
            # 跳过隐藏目录
            dirs[:] = [d for d in dirs if not d.startswith('.')]
            
            for f in files:
                # 跳过隐藏文件
                if f.startswith('.'):
                    continue
                
                full_path = os.path.join(root, f)
                
                # 扫描单个文件
                record = scan_file(full_path, base_path)
                if record:
                    records.append(record)
    
    return records


def scan_directory_incremental(
    username: str,
    allowed_paths: List[str],
    last_scan_time: float = 0
) -> List[Dict]:
    """增量扫描：只返回 mtime > last_scan_time 的文件。
    
    Args:
        username: 用户名
        allowed_paths: 允许扫描的根目录列表
        last_scan_time: 上次扫描时间戳
    
    Returns:
        新增或修改的文件记录列表
    """
    all_records = scan_universal(username, allowed_paths)
    
    # 过滤出新增/修改的文件
    incremental = [
        r for r in all_records
        if r['mtime'] > last_scan_time
    ]
    
    return incremental
