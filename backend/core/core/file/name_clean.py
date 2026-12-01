"""视频文件名清洗：删除开头域名前缀、把点号换成空格。

原为 api/guaxiao/services/name.py 的 _clean_video_name；
因 smart_scraper 下沉 core 而提取到公共层，避免 core 反向依赖 api。
"""
import os
import re


def clean_video_name(filename):
    """清理视频文件名：删除开头的域名前缀，将点号替换为空格。"""
    if not filename:
        return filename
    name = os.path.splitext(filename)[0]
    name = re.sub(r'^[a-zA-Z0-9.-]+\@', '', name)
    name = name.replace('.', ' ')
    name = re.sub(r'\s+', ' ', name).strip()
    return name


# ===== 文件名日期识别 =====

# 只认「带分隔符的三段式日期」两种写法：
#   4 位年：2025.04.08 / 2025-09-12 / 2025/4/8
#   2 位年：26.5.13 / 25.09.12        → 补 20 前缀
# 刻意不认 6/8 位连写：实测 8 位连写命中的全是 md5 哈希片段（45865171…），
# 6 位连写混着站点号（489155）与媒体编号（050517-424-carib），误判率极高。
_DATE_PATTERNS = (
    re.compile(r'(?<!\d)(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})(?!\d)'),
    re.compile(r'(?<!\d)(\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})(?!\d)'),
)
_DATE_MIN_YEAR = 1970
_DATE_MAX_YEAR = 2099


def extract_date_from_name(text):
    """从视频【文件名】中提取日期，返回 'YYYY.M.D'（月、日不补零）；识别不出返回 ''。

    例：
        'www.98T.la@26.05.25.Asian.Teen.Anal.mp4'          → '2026.5.25'
        'www.98T.la@公雞俱樂部2025.04.08蕩婦經理PART.1.MP4' → '2025.4.8'
        'xxx/2026-03-22_at_07-.mp4'                        → '2026.3.22'

    ⚠ 只看 basename，**不取目录名**：实测 `@1/sp_2026.7.29/` 这类目录是「下载批次日期」，
    把整条路径纳入识别会给该目录下所有视频（含自带日期的 `OnlyFans.25.05.16.…`）
    统一打上批次日期，属于系统性误判。传入完整路径时会自动取末段。
    按出现顺序取第一个合法日期。
    """
    if not text:
        return ''
    raw = os.path.basename(str(text).replace('\\', '/'))
    for pat in _DATE_PATTERNS:
        for m in pat.finditer(raw):
            y_s, mo_s, d_s = m.group(1), m.group(2), m.group(3)
            year = int(y_s)
            if len(y_s) == 2:
                year += 2000
            month, day = int(mo_s), int(d_s)
            # 逐项校验，挡掉 '0013-1'、'0250-2' 这类媒体编号形态（它们连三段都凑不齐，
            # 但大数字排列仍可能误入，故月份/日期/年份范围都要卡）
            if not (_DATE_MIN_YEAR <= year <= _DATE_MAX_YEAR):
                continue
            if not (1 <= month <= 12 and 1 <= day <= 31):
                continue
            return '%d.%d.%d' % (year, month, day)
    return ''
