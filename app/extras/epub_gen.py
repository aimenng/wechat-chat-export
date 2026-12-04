# -*- coding: utf-8 -*-
r"""EPUB 电子书生成 v3：轻量链接版（默认不打包媒体，体积 KB 级）。

generate(msgs, media_map, self_id, peer_name, out_dir, embed=False) -> EPUB 路径

- 默认链接版：图片/语音/视频/文件全部以 <a href="media/..."> 指向同目录
  media\ 文件夹里的本地文件（ZIP 里不写任何媒体，纯文字+章节+清单）。
  阅读器支持「打开本地文件」时点击即跳转/播放；WPS 等阅读器不解析本地
  链接时，按媒体旁标注的 media\相对路径 到文件夹里找同名文件即可。
- embed=True 才走 v2 的全媒体内嵌（体积大，仅存档场景用）。
"""
import datetime
import html as _html
import mimetypes
import os
import re
import shutil
import uuid
import zipfile

STYLE = """
body{font-family:serif;line-height:1.8;margin:1em}
h1{font-size:1.3em;margin:0.6em 0}
.me{color:#2b6d3f}.peer{color:#333}
.meta{color:#999;font-size:0.8em}
.sys{color:#999;font-size:0.85em;text-align:center}
.card{border:1px solid #ddd;border-radius:6px;padding:0.4em 0.8em;margin:0.3em 0;font-size:0.9em}
a{color:#3f7fbf}
.path{color:#999;font-size:0.75em;word-break:break-all}
"""


def esc(s):
    return _html.escape(str(s or ""))


def cdata(x, tag):
    m = re.search(rf"<{tag}>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</{tag}>", x, re.S)
    return (m.group(1).strip() if m else "")


def _appmsg(x):
    return {t: cdata(x, t) for t in ("title", "des", "url", "type")}


def _rel_media(path, out_dir):
    r"""媒体文件相对 EPUB 的路径（EPUB 与 media\ 同级，统一 media/…）。"""
    if not path:
        return None
    ap = os.path.abspath(path)
    md = os.path.join(os.path.abspath(out_dir), "media")
    if ap.startswith(md + os.sep):
        return "media/" + os.path.relpath(ap, md).replace("\\", "/")
    return os.path.relpath(ap, os.path.abspath(out_dir)).replace("\\", "/")


def _media_line(icon, name, rel, note=""):
    """统一的媒体行：可点链接 + 相对路径标注。"""
    if not rel:
        return f'<div class="card">{icon} {esc(name)}（未同步到本机）</div>'
    return (f'<div class="card">{icon} <a href="{esc(rel)}">{esc(name)}</a>{esc(note)}'
            f'<br/><span class="path">📂 {esc(rel)}</span></div>')


def _body_html(m, mmap, self_id, peer_name, out_dir, embed, pack):
    ty = m.get("type") or ""
    c = m.get("content") or ""
    path = mmap.get((m.get("local_id"), m.get("shard")))
    who = "me" if m.get("sender_username") == self_id else "peer"
    ts = m.get("create_time") or (m.get("sort_seq") or 0) / 1000
    tstr = datetime.datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")
    name = "我" if who == "me" else peer_name
    head = f'<div class="meta">{esc(name)} · {tstr}</div>'
    rel = _rel_media(path, out_dir)

    if ty == "系统消息":
        txt = re.sub(r"<[^>]+>", "", c).strip()
        return f'<p class="sys">{esc(txt)}</p>'
    if ty == "文本":
        return f'{head}<div class="{who}"><p>{esc(c)}</p></div>'
    if ty in ("图片", "表情包", "动画表情"):
        if embed and path and os.path.exists(path):
            fn = pack.add(path)
            if fn:
                return f'{head}<div class="{who}"><img src="media/{esc(fn)}" alt="图片"/></div>'
        return f'{head}<div class="{who}">' + _media_line("🖼", "图片", rel, "（仅缩略图）" if path and "_thumb" in str(path) else "") + "</div>"
    if ty == "语音":
        return f'{head}<div class="{who}">' + _media_line("🎤", "语音（MP3）", rel) + "</div>"
    if ty == "视频":
        return f'{head}<div class="{who}">' + _media_line("🎬", "视频", rel) + "</div>"
    if ty == "红包":
        a = _appmsg(c)
        return f'{head}<div class="card">🧧 {esc(a["des"]) or "微信红包"}</div>'
    if ty in ("文件", "文件/链接/卡片"):
        a = _appmsg(c)
        if a.get("type") == "2000":
            amt = re.search(r"转账([\d.]+)元", a.get("des", "") + a.get("title", ""))
            return f'{head}<div class="card">💸 转账 {f"￥{amt.group(1)}" if amt else ""} {esc(a["title"])}</div>'
        if a.get("type") == "6":
            fname = a.get("title") or (os.path.basename(path) if path else "文件")
            return f'{head}<div class="{who}">' + _media_line("📄", fname, rel) + "</div>"
        t, d, u = a.get("title"), a.get("des"), a.get("url")
        line = f'<div class="card">🔗 {esc(t)}' + (f' — {esc(d)}' if d else "") + (f'<br/><a href="{esc(u)}">{esc(u)}</a>' if u else "") + "</div>"
        return f'{head}{line}'
    if ty == "音视频通话":
        status = cdata(c, "msg") or "通话"
        dur = cdata(c, "duration")
        dtxt = ""
        try:
            d = int(dur)
            dtxt = f"，{d // 60}分{d % 60}秒" if d > 0 else ""
        except Exception:
            pass
        return f'{head}<div class="card">📞 音视频通话 · {esc(status)}{dtxt}</div>'
    txt = re.sub(r"<[^>]+>", " ", c).strip()
    return f'{head}<div class="card">[{esc(ty)}] {esc(txt[:100])}</div>'


class _MediaPack:
    """仅 embed=True 使用：收集要打包进 EPUB 的媒体文件。"""

    def __init__(self, tmp_root):
        self.tmp_root = tmp_root
        self.files = []
        self._src_to_fn = {}
        os.makedirs(tmp_root, exist_ok=True)

    def add(self, src):
        if not src or not os.path.exists(src):
            return None
        if src in self._src_to_fn:
            return self._src_to_fn[src]
        base = os.path.basename(src)
        fn = base
        i = 1
        while fn in self.files:
            stem, ext = os.path.splitext(base)
            fn = f"{stem}_{i}{ext}"
            i += 1
        shutil.copyfile(src, os.path.join(self.tmp_root, fn))
        self.files.append(fn)
        self._src_to_fn[src] = fn
        return fn


_MT = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif",
    "webp": "image/webp", "svg": "image/svg+xml",
    "mp3": "audio/mpeg", "wav": "audio/wav", "m4a": "audio/mp4", "aac": "audio/aac",
    "mp4": "video/mp4", "webm": "video/webm", "mov": "video/quicktime",
}


def generate(msgs, media_map, self_id, peer_name, out_dir, embed=False):
    book_id = uuid.uuid4().hex[:12]
    title = f"与 {peer_name} 的聊天记录"
    mmap = {}
    for r in media_map:
        key = (r["local_id"], r["shard"])
        if r.get("type") == "语音" and r.get("path_mp3"):
            mmap[key] = r["path_mp3"]
        else:
            mmap[key] = r["path"]

    chapters = {}
    for m in sorted(msgs, key=lambda x: x.get("sort_seq") or 0):
        ts = m.get("create_time") or (m.get("sort_seq") or 0) / 1000
        key = datetime.datetime.fromtimestamp(ts).strftime("%Y-%m")
        chapters.setdefault(key, []).append(m)

    tmp_media = os.path.join(out_dir, ".epub_media_tmp")
    pack = _MediaPack(tmp_media) if embed else None

    chapter_xml = {}
    for key, ms in chapters.items():
        body = "\n".join(_body_html(m, mmap, self_id, peer_name, out_dir, embed, pack) for m in ms)
        chapter_xml[key] = (f'<?xml version="1.0" encoding="utf-8"?>\n'
                            f'<!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml">'
                            f'<head><title>{key}</title><link rel="stylesheet" href="style.css"/></head>'
                            f'<body><h1>{key}</h1>{body}</body></html>')

    ts_all = [m["create_time"] for m in msgs if m.get("create_time")]
    d0 = datetime.datetime.fromtimestamp(ts_all[0]).strftime("%Y-%m-%d") if ts_all else "?"
    d1 = datetime.datetime.fromtimestamp(ts_all[-1]).strftime("%Y-%m-%d") if ts_all else "?"
    mode_desc = ("媒体内嵌存档版" if embed else
                 "轻量链接版：媒体不打包，点击图片/语音/视频/文件链接跳转到同目录 media\\ 文件夹中的本地文件；"
                 "阅读器不支持本地链接时，按每条媒体下方标注的 media\\ 相对路径到文件夹里找同名文件即可")
    desc = f"{len(msgs)} 条消息，{d0} ~ {d1}。{mode_desc}。由「微信聊天记录导出」工具生成。"

    manifest_items = ['<item id="style" href="style.css" media-type="text/css"/>',
                      '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>']
    spine_items = []
    nav_items = []
    for i, key in enumerate(sorted(chapter_xml)):
        fname = f"chapter-{i}.xhtml"
        manifest_items.append(f'<item id="ch{i}" href="{fname}" media-type="application/xhtml+xml"/>')
        spine_items.append(f'<itemref idref="ch{i}"/>')
        nav_items.append(f'<li><a href="{fname}">{key}</a></li>')
    if embed and pack:
        for i, fn in enumerate(pack.files):
            ext = os.path.splitext(fn)[1].lower().lstrip(".")
            mt = _MT.get(ext) or mimetypes.guess_type(fn)[0] or "application/octet-stream"
            manifest_items.append(f'<item id="m{i}" href="media/{esc(fn)}" media-type="{mt}"/>')

    opf = (f'<?xml version="1.0" encoding="utf-8"?>\n'
           f'<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="bid" version="3.0">'
           f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
           f'<dc:identifier id="bid">urn:uuid:{book_id}</dc:identifier>'
           f'<dc:title>{esc(title)}</dc:title><dc:language>zh-CN</dc:language>'
           f'<dc:description>{esc(desc)}</dc:description>'
           f'<meta property="dcterms:modified">{datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")}</meta>'
           f'</metadata><manifest>{"".join(manifest_items)}</manifest>'
           f'<spine>{"".join(spine_items)}</spine></package>')

    nav = (f'<?xml version="1.0" encoding="utf-8"?>\n'
           f'<!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml"><head><title>目录</title></head>'
           f'<body><nav epub:type="toc"><h1>{esc(title)}</h1><ol>{"".join(nav_items)}</ol></nav></body></html>')

    container = ('<?xml version="1.0" encoding="UTF-8"?>'
                 '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                 '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                 '</rootfiles></container>')

    epub_path = os.path.join(out_dir, f"聊天记录_{peer_name}.epub")
    with zipfile.ZipFile(epub_path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip")  # 必须首个且不压缩
        z.writestr("META-INF/container.xml", container)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/nav.xhtml", nav)
        z.writestr("OEBPS/style.css", STYLE)
        for i, key in enumerate(sorted(chapter_xml)):
            z.writestr(f"OEBPS/chapter-{i}.xhtml", chapter_xml[key])
        if embed and pack:
            for fn in pack.files:
                z.write(os.path.join(tmp_media, fn), f"OEBPS/media/{fn}")
    if embed:
        shutil.rmtree(tmp_media, ignore_errors=True)
    return epub_path
