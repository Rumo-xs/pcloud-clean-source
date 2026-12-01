"""HLS 播放列表改写 —— 把 m3u8 里的每一条 URI 换成宿主同源代理引用。

纯文本变换，**不做任何 IO**：这样能直接拿真实播放列表做回归断言，
也可以在宿主侧换传输（同源查询串 / 一次性令牌）时不动业务。

为什么要逐条改写：远端 m3u8 里的分片与密钥 URI
  - 可能是**相对路径**（`seg1.ts` / `../v/seg1.ts`），浏览器会按"播放列表所在源"解析；
  - 即使绝对，也带防盗链（需要 Referer/UA），浏览器直连必被拒。
所以播放列表与它的全部分片/密钥都必须经过宿主代理，URI 一律改写成
`<proxy_base>?<ref>` 形式（`ref` 由调用方注入的 `make_ref` 生成，通常是签名串）。

⚠ `#EXT-X-KEY` 行**不能删也不能只改一半**：它带 `URI="key"` 属性，
必须把属性值替换掉；丢掉它会让 AES-128 加密的流变成一堆乱码。
"""
from __future__ import annotations

from urllib.parse import urljoin

TAG_WITH_URI = ('#EXT-X-KEY', '#EXT-X-MAP', '#EXT-X-MEDIA', '#EXT-X-PART',
                '#EXT-X-PRELOAD-HINT', '#EXT-X-SESSION-KEY')


def looks_like_playlist(url: str, content_type: str, head: str) -> bool:
    """判断响应是否为 HLS 播放列表（扩展名 / content-type / 正文首行三选一）。"""
    ctype = (content_type or '').lower()
    if 'mpegurl' in ctype:
        return True
    path = (url or '').split('?')[0].lower()
    if path.endswith('.m3u8') or path.endswith('.m3u'):
        return True
    return (head or '').lstrip().startswith('#EXTM3U')


def _rewrite_attr_uris(line: str, base_url: str, make_ref) -> str:
    """把标签行里所有 `URI="..."` 属性替换成代理引用。"""
    out, idx = [], 0
    marker = 'URI="'
    while True:
        pos = line.find(marker, idx)
        if pos < 0:
            out.append(line[idx:])
            break
        end = line.find('"', pos + len(marker))
        if end < 0:                                    # 引号不闭合：原样保留
            out.append(line[idx:])
            break
        raw = line[pos + len(marker):end].strip()
        out.append(line[idx:pos])
        if raw:
            absolute = urljoin(base_url, raw)
            out.append('URI="%s"' % make_ref(absolute))
        else:
            out.append('URI=""')
        idx = end + 1
    return ''.join(out)


def rewrite(text: str, base_url: str, make_ref) -> str:
    """改写播放列表文本。

    `make_ref(absolute_url) -> str` 返回代理查询串（不含前导 `?`）。
    行尾保持 `\\n`（NDJSON 无关，但浏览器/hls.js 对 CRLF 宽容度不同，统一为 LF）。
    """
    out = []
    for raw_line in (text or '').splitlines():
        line = raw_line.strip()
        if not line:
            out.append('')
            continue
        if line.startswith('#'):
            if any(line.startswith(tag) for tag in TAG_WITH_URI):
                out.append(_rewrite_attr_uris(line, base_url, make_ref))
            else:
                out.append(line)                       # 其它标签原样保留
            continue
        out.append(make_ref(urljoin(base_url, line)))
    return '\n'.join(out) + '\n'
