# -*- coding: utf-8 -*-
"""仿微信聊天界面的 HTML 时间线渲染模块 v2

render(messages, media_map, out_dir, self_id, peer_name, peer_id, embed_media=False)
    -> 生成的 HTML 路径。内置全文搜索框（纯前端，file:// 双击即用）、A4 打印样式。
verify(html_path, out_dir) -> 结构校验报告
"""
import base64
import datetime
import html
import mimetypes
import os
import re


def esc(s):
    return html.escape(str(s or ""))


def linkify(s):
    def rep(m):
        u = m.group(0)
        return f'<a href="{u}" target="_blank" rel="noopener">{esc(u)}</a>'
    return re.sub(r"https?://[^\s<>\"']+", rep, s)


def cdata(x, tag):
    m = re.search(rf"<{tag}>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</{tag}>", x, re.S)
    return (m.group(1).strip() if m else "")


def parse_appmsg(x):
    return {t: cdata(x, t) for t in ("title", "des", "url", "type", "action")}


def fmt_time(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%H:%M")


def fmt_day(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%Y年%m月%d日")


def data_uri(path):
    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
    b64 = base64.b64encode(open(path, "rb").read()).decode()
    return f"data:{mime};base64,{b64}"


CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"PingFang SC","Microsoft YaHei",sans-serif;background:#ededed;color:#111}
header{position:sticky;top:0;background:#2b2b2b;color:#fff;padding:10px 16px;z-index:9}
header h1{font-size:16px}header .s{font-size:12px;color:#aaa;margin-top:4px}
#q{width:100%;margin-top:8px;padding:7px 10px;border:none;border-radius:6px;font-size:14px;outline:none}
#qn{font-size:12px;color:#8fd18f;margin-left:8px}
.hint{font-size:11px;color:#888;margin-top:3px}
main{max-width:820px;margin:0 auto;padding:16px 12px 60px}
.day{text-align:center;margin:18px 0 8px;color:#999;font-size:12px}
.sys{text-align:center;margin:10px 0;color:#999;font-size:12px}
.row{display:flex;margin:10px 0;gap:8px}
.row.me{flex-direction:row-reverse}
.row.hit .bubble,.row.hit .card{outline:2px solid #ff9800}
.avatar{width:40px;height:40px;border-radius:6px;flex:none;display:flex;align-items:center;justify-content:center;color:#fff;font-size:16px}
.avatar.g{background:#4a9d5b}.avatar.b{background:#3f7fbf}
.body{max-width:70%}
.meta{font-size:11px;color:#999;margin:0 4px 4px}
.row.me .meta{text-align:right}
.bubble{display:inline-block;background:#fff;padding:10px 12px;border-radius:8px;line-height:1.6;word-break:break-word;white-space:pre-wrap}
.row.me .bubble{background:#95ec69}
.bubble.dim{background:#f5f5f5;color:#888;font-size:13px}
img.photo{max-width:240px;max-height:320px;border-radius:8px;display:block}
video.photo{max-width:280px;border-radius:8px}
.sub{font-size:11px;color:#999;margin-top:4px}
.card{display:flex;gap:10px;align-items:center;background:#fff;border-radius:8px;padding:10px 12px;text-decoration:none;color:#111;min-width:220px;max-width:320px}
.card .ico{font-size:22px}
.card .t{font-size:14px;line-height:1.4;word-break:break-all}
.card .s{font-size:12px;color:#999;margin-top:3px}
.card.hongbao{background:#f9d9a8}
.card.transfer{background:#fde3c8}
.card.dim{opacity:.75}
audio{width:240px}
footer{max-width:820px;margin:20px auto;padding:12px;color:#999;font-size:12px;text-align:center}
@media print{
 @page{size:A4;margin:14mm}
 body{background:#fff}
 header{position:static;background:#fff;color:#000;border-bottom:2px solid #000}
 header .s,.hint{color:#555}
 #q,#qn{display:none}
 .row,.sys{break-inside:avoid}
 .bubble{border:1px solid #ccc}
 .row.me .bubble{background:#e6f7d9}
 img.photo,video.photo{max-width:100%}
 a{color:#000}
}
"""

SEARCH_JS = """
const box=document.getElementById('q');
const rows=[...document.querySelectorAll('.row,.sys')];
const days=[...document.querySelectorAll('.day')];
let hits=[],hi=-1;
box.addEventListener('input',()=>{
  const q=box.value.trim().toLowerCase();hits=[];hi=-1;
  rows.forEach(r=>{
    const t=(r.dataset.s||'').toLowerCase();
    const ok=!q||t.includes(q);
    r.style.display=ok?'':'none';r.classList.remove('hit');
    if(q&&ok){hits.push(r);r.classList.add('hit');}
  });
  days.forEach(d=>d.style.display=q?'none':'');
  document.getElementById('qn').textContent=q?('命中 '+hits.length+' 条（回车跳下一条）'):'';
});
box.addEventListener('keydown',e=>{
  if(e.key==='Enter'&&hits.length){hi=(hi+1)%hits.length;hits[hi].scrollIntoView({block:'center',behavior:'smooth'});}
});
"""


def render(msgs, media_map, out_dir, self_id, peer_name, peer_id, embed_media=False):
    """生成聊天记录_<昵称>.html。media_map 键为 (local_id, shard)。
    embed_media=True 时图片/语音/视频以 base64 内嵌（单文件，体积大）。"""
    mmap = {}
    for r in media_map:
        key = (r["local_id"], r["shard"])
        # 语音优先引用已转码的 mp3（浏览器可播），其余用原始 path
        if r.get("type") == "语音" and r.get("path_mp3"):
            mmap[key] = r["path_mp3"]
        else:
            mmap[key] = r["path"]

    def rel(p, embed_ok=False):
        if not p:
            return None
        if embed_media and embed_ok and os.path.exists(p):
            try:
                return data_uri(p)
            except OSError:
                pass
        return os.path.relpath(p, out_dir).replace("\\", "/")

    def render_one(m):
        ty = m.get("type") or ""
        c = m.get("content") or ""
        path = mmap.get((m.get("local_id"), m.get("shard")))
        plain = ""   # 供搜索的纯文本

        if ty == "系统消息":
            txt = re.sub(r"<[^>]+>", "", c).strip()
            return "sys", esc(txt), txt

        if ty == "文本":
            return "msg", f'<div class="bubble">{linkify(esc(c))}</div>', c

        if ty in ("图片", "表情包", "动画表情"):
            rp = rel(path, embed_ok=True)
            plain = f"[{ty}]"
            if rp:
                label = '<div class="sub">（原图未同步，仅缩略图）</div>' if "_thumb" in rp else ""
                return "msg", f'<a href="{rp}" target="_blank"><img class="photo" src="{rp}" loading="lazy"></a>{label}', plain
            return "msg", f'<div class="bubble dim">[{esc(ty)}] 未同步到本机</div>', plain

        if ty == "语音":
            rp = rel(path, embed_ok=True)
            if rp:
                if embed_media:
                    return "msg", f'<audio controls src="{rp}"></audio>', "[语音]"
                return "msg", (f'<audio controls src="{rp}"></audio>'
                               f'<div class="sub"><a href="{rp}" download>⬇ 下载 MP3</a></div>'), "[语音]"
            return "msg", '<div class="bubble dim">[语音] 未同步到本机</div>', "[语音]"

        if ty == "视频":
            rp = rel(path, embed_ok=True)
            if rp:
                return "msg", f'<video controls class="photo" src="{rp}"></video>', "[视频]"
            return "msg", '<div class="bubble dim">[视频] 未同步到本机</div>', "[视频]"

        if ty == "红包":
            a = parse_appmsg(c)
            plain = f"[红包] {a['des']}"
            return "msg", (f'<div class="card hongbao"><div class="ico">🧧</div>'
                           f'<div><div class="t">{esc(a["des"]) or "微信红包"}</div>'
                           f'<div class="s">微信红包</div></div></div>'), plain

        if ty == "音视频通话":
            status = cdata(c, "msg") or "通话"
            dur = cdata(c, "duration")
            try:
                d = int(dur)
                dtxt = f" · 时长 {d // 60}:{d % 60:02d}" if d > 0 else ""
            except Exception:
                dtxt = ""
            plain = f"[音视频通话] {status}{dtxt}"
            return "msg", f'<div class="bubble dim">📞 音视频通话 · {esc(status)}{dtxt}</div>', plain

        if ty in ("文件", "文件/链接/卡片"):
            a = parse_appmsg(c)
            at = a.get("type", "")
            if at == "2000":  # 转账
                amt = re.search(r"转账([\d.]+)元", a.get("des", "") + a.get("title", ""))
                amt = f"¥{amt.group(1)}" if amt else ""
                plain = f"[转账] {amt} {a['title']} {a['des']}"
                return "msg", (f'<div class="card transfer"><div class="ico">💸</div>'
                               f'<div><div class="t">{amt} {esc(a["title"])}</div>'
                               f'<div class="s">{esc(a["des"])}</div></div></div>'), plain
            if at == "6":  # 真文件
                name = a.get("title") or (os.path.basename(path) if path else "文件")
                rp = rel(path)  # 文件永不内嵌
                plain = f"[文件] {name}"
                if rp:
                    return "msg", (f'<a class="card file" href="{rp}" target="_blank">'
                                   f'<div class="ico">📄</div><div><div class="t">{esc(name)}</div>'
                                   f'<div class="s">点击下载/查看</div></div></a>'), plain
                return "msg", (f'<div class="card file dim"><div class="ico">📄</div>'
                               f'<div><div class="t">{esc(name)}</div>'
                               f'<div class="s">文件已过期，本机无副本</div></div></div>'), plain
            title, des, url = a.get("title"), a.get("des"), a.get("url")
            plain = f"[链接/卡片] {title} {des} {url}".strip()
            inner = (f'<div class="t">{esc(title) or "链接"}</div>'
                     + (f'<div class="s">{esc(des)}</div>' if des else ""))
            if url:
                return "msg", f'<a class="card link" href="{esc(url)}" target="_blank" rel="noopener"><div class="ico">🔗</div><div>{inner}</div></a>', plain
            return "msg", f'<div class="card link dim"><div class="ico">🔗</div><div>{inner}</div></div>', plain

        txt = re.sub(r"<[^>]+>", " ", c).strip()
        return "msg", f'<div class="bubble dim">[{esc(ty)}] {esc(txt[:120])}</div>', f"[{ty}] {txt}"

    rows = []
    last_day = None
    for m in sorted(msgs, key=lambda x: x.get("sort_seq") or 0):
        ts = m.get("create_time") or (m.get("sort_seq") or 0) / 1000
        day = fmt_day(ts)
        if day != last_day:
            rows.append(f'<div class="day">{day}</div>')
            last_day = day
        kind, inner, plain = render_one(m)
        if kind == "sys":
            rows.append(f'<div class="sys" data-s="{esc(plain)}">{inner}</div>')
            continue
        side = "me" if m.get("sender_username") == self_id else "peer"
        name = "我" if side == "me" else peer_name
        avatar = ("我" if side == "me" else (peer_name or "友"))[0]
        search_txt = f"{name} {fmt_time(ts)} {plain}"
        rows.append(
            f'<div class="row {side}" data-s="{esc(search_txt)}">'
            f'<div class="avatar {"g" if side == "peer" else "b"}">{esc(avatar)}</div>'
            f'<div class="body"><div class="meta">{esc(name)} · {fmt_time(ts)}</div>{inner}</div></div>')

    ts_all = [m["create_time"] for m in msgs if m.get("create_time")]
    d0 = datetime.datetime.fromtimestamp(ts_all[0]).strftime("%Y-%m-%d") if ts_all else "?"
    d1 = datetime.datetime.fromtimestamp(ts_all[-1]).strftime("%Y-%m-%d") if ts_all else "?"
    media_files = []
    for root, _dirs, files in os.walk(os.path.join(out_dir, "media")):
        for f in files:
            fp = os.path.join(root, f)
            if os.path.getsize(fp) > 1 and not f.endswith(".txt"):
                media_files.append(fp)
    embed_note = " · 单文件内嵌版" if embed_media else ""

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>与 {esc(peer_name)} 的聊天记录</title>
<style>{CSS}</style></head><body>
<header><h1>与「{esc(peer_name)}」（{esc(peer_id)}）的聊天记录</h1>
<div class="s">{len(msgs)} 条消息 · {d0} ~ {d1} · 媒体文件 {len(media_files)} 个{embed_note} · 导出时间 {datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}</div>
<input id="q" type="search" placeholder="搜索聊天记录…（回车跳下一条）" autocomplete="off"><span id="qn"></span>
<div class="hint">浏览器里 Ctrl+P 可直接打印 / 另存 PDF（已适配 A4 版式）</div></header>
<main>
{chr(10).join(rows)}
</main>
<footer>由「微信聊天记录导出」工具从本地微信数据库解密导出 · 仅供个人留存</footer>
<script>{SEARCH_JS}</script>
</body></html>"""

    html_path = os.path.join(out_dir, f"聊天记录_{peer_name}.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(doc)
    return html_path


def verify(html_path, out_dir):
    """校验 HTML：媒体引用可达性 + 行数统计，返回报告字符串。"""
    h = open(html_path, encoding="utf-8").read()
    refs = re.findall(r'(?:src|href)="((?:\.\./)?media/[^"]+)"', h)
    uniq = sorted(set(refs))
    missing = [r for r in uniq if not os.path.exists(os.path.normpath(os.path.join(out_dir, r)))]
    rows = h.count('class="row ')
    sys_n = h.count('class="sys"')
    days = h.count('class="day"')
    ok = "通过" if not missing else f"缺失 {missing}"
    searchable = h.count("data-s=")
    return (f"媒体引用 {len(refs)} 处（{len(uniq)} 个文件）{ok}；"
            f"消息行 {rows} + 系统消息 {sys_n}；日期分隔 {days}；可搜索行 {searchable}；"
            f"图 {h.count('<img class=\"photo\"')} 处 · 文件卡 {h.count('class=\"card file')} · "
            f"转账 {h.count('class=\"card transfer')} · 红包 {h.count('class=\"card hongbao')} · "
            f"链接卡 {h.count('class=\"card link')}")
