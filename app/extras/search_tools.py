# -*- coding: utf-8 -*-
"""全文搜索配套：FTS5 索引 + 导出目录导航页

build_search_json(msgs, self_id, peer_name) -> 搜索用轻量记录列表
build_fts_sqlite(msgs, self_id, peer_name, out_dir) -> wce-search.sqlite（FTS5，CLI 可查）
render_nav(out_root) -> 导出\\index.html（联系人们一览 + 跨会话全文搜索，纯前端 file:// 可用）
"""
import datetime
import html as _html
import json
import os
import re
import sqlite3


def esc(s):
    return _html.escape(str(s or ""))


def plain_text(m):
    """从一条消息里提取可搜索纯文本。"""
    ty = m.get("type") or ""
    c = m.get("content") or ""
    if ty in ("文本", "系统消息"):
        return re.sub(r"<[^>]+>", " ", c).strip()
    if ty in ("文件", "文件/链接/卡片", "红包"):
        parts = re.findall(r"<(title|des|url)>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</\1>", c, re.S)
        return " ".join(p[1].strip() for p in parts if p[1].strip()) or f"[{ty}]"
    if ty == "音视频通话":
        m2 = re.search(r"<msg>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</msg>", c, re.S)
        return f"[音视频通话] {m2.group(1).strip() if m2 else ''}"
    return f"[{ty}]"


def build_search_json(msgs, self_id, peer_name):
    out = []
    for m in msgs:
        txt = plain_text(m)
        if not txt:
            continue
        ts = m.get("create_time") or (m.get("sort_seq") or 0) / 1000
        out.append({
            "d": datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M"),
            "s": "我" if m.get("sender_username") == self_id else peer_name,
            "x": txt[:300],
        })
    return out


def build_fts_sqlite(msgs, self_id, peer_name, out_dir):
    """FTS5 索引，供命令行/PowerBI 类工具直接查：
    sqlite3 wce-search.sqlite "SELECT * FROM msg WHERE msg MATCH '关键词'" """
    path = os.path.join(out_dir, "wce-search.sqlite")
    try:
        if os.path.exists(path):
            os.remove(path)
        con = sqlite3.connect(path)
        con.execute("CREATE VIRTUAL TABLE msg USING fts5(d, s, x)")
        for r in build_search_json(msgs, self_id, peer_name):
            con.execute("INSERT INTO msg(d,s,x) VALUES (?,?,?)", (r["d"], r["s"], r["x"]))
        con.commit()
        con.close()
        return path
    except Exception as e:
        return f"（FTS 索引生成失败：{e}）"


NAV_CSS = """
body{font-family:"PingFang SC","Microsoft YaHei",sans-serif;background:#f5f6f8;color:#222;max-width:900px;margin:0 auto;padding:24px 16px 60px}
h1{font-size:22px}.sub{color:#888;font-size:13px;margin:6px 0 16px}
#q{width:100%;padding:10px 14px;border:1px solid #ddd;border-radius:8px;font-size:15px;outline:none}
#qn{font-size:12px;color:#4a9d5b;margin:6px 0}
.card{display:block;background:#fff;border-radius:10px;padding:16px;margin:10px 0;box-shadow:0 1px 3px rgba(0,0,0,.06);text-decoration:none;color:#222}
.card:hover{box-shadow:0 2px 8px rgba(0,0,0,.12)}
.card .n{font-size:17px;font-weight:600}.card .m{font-size:12px;color:#999;margin-top:6px}
.links{margin-top:8px;font-size:13px}.links a{color:#3f7fbf;margin-right:14px;text-decoration:none}
.hit{background:#fff;border-radius:8px;padding:10px 14px;margin:6px 0;box-shadow:0 1px 2px rgba(0,0,0,.05);font-size:13px}
.hit .who{color:#4a9d5b;font-size:11px}.hit .txt{margin-top:3px;line-height:1.5}
.hit a{color:#3f7fbf;text-decoration:none;font-size:11px}
footer{color:#999;font-size:12px;text-align:center;margin-top:30px}
"""

NAV_JS = """
const DATA=__DATA__;
const box=document.getElementById('q');const rs=document.getElementById('rs');
box.addEventListener('input',()=>{
  const q=box.value.trim().toLowerCase();
  if(!q){rs.innerHTML='';document.getElementById('qn').textContent='';return;}
  let n=0,out=[];
  for(const rec of DATA){
    if(rec.x.toLowerCase().includes(q)){
      n++;
      if(out.length<200){
        out.push('<div class="hit"><div class="who">'+rec.c+' · '+rec.s+' · '+rec.d+'</div>'+
          '<div class="txt">'+rec.x.replace(/</g,'&lt;')+'</div>'+
          '<a href="'+rec.h+'">打开聊天记录 →</a></div>');
      }
    }
  }
  document.getElementById('qn').textContent='命中 '+n+' 条（最多显示前 200 条）';
  rs.innerHTML=out.join('');
});
"""


def render_nav(out_root):
    """扫描导出目录下所有联系人文件夹，生成导航首页。

    兼容 v3（分享包/…html + _private/messages.json）与 v2（平铺）两种目录结构。
    """
    contacts = []
    data = []
    for name in sorted(os.listdir(out_root)):
        folder = os.path.join(out_root, name)
        if not os.path.isdir(folder) or name.startswith("."):
            continue
        priv = os.path.join(folder, "_private")
        share = os.path.join(folder, "分享包")
        has_share = os.path.isdir(share)
        msg_file = (os.path.join(priv, "messages.json")
                    if os.path.exists(os.path.join(priv, "messages.json"))
                    else os.path.join(folder, "messages.json"))
        if not os.path.exists(msg_file):
            continue
        try:
            msgs = json.load(open(msg_file, encoding="utf-8"))
        except Exception:
            continue
        # 可见产物所在目录（分享包 or 平铺根）
        visible = share if has_share else folder
        prefix = f"{name}/分享包" if has_share else name
        # 推断昵称与统计
        htmls = [f for f in os.listdir(visible) if f.startswith("聊天记录_") and f.endswith(".html")]
        peer = htmls[0][len("聊天记录_"):-len(".html")] if htmls else name
        ts = [m.get("create_time") for m in msgs if m.get("create_time")]
        d0 = datetime.datetime.fromtimestamp(ts[0]).strftime("%Y-%m-%d") if ts else "?"
        d1 = datetime.datetime.fromtimestamp(ts[-1]).strftime("%Y-%m-%d") if ts else "?"
        media_dir = os.path.join(visible, "media")
        media_n = 0
        if os.path.isdir(media_dir):
            for _r, _d, fs in os.walk(media_dir):
                media_n += sum(1 for f in fs if os.path.getsize(os.path.join(_r, f)) > 1)
        links = {"html": htmls[0] if htmls else None,
                 "report": "统计报告.html" if os.path.exists(os.path.join(visible, "统计报告.html")) else None,
                 "epub": next((f for f in os.listdir(visible) if f.endswith(".epub")), None),
                 "ics": "日历事件.ics" if os.path.exists(os.path.join(visible, "日历事件.ics")) else None}
        contacts.append({"name": peer, "folder": prefix, "count": len(msgs),
                         "d0": d0, "d1": d1, "media": media_n, "links": links})
        self_id_guess = None
        snd = {}
        for m in msgs:
            u = m.get("sender_username")
            if u:
                snd[u] = snd.get(u, 0) + 1
        if len(snd) >= 2:
            self_id_guess = max(snd, key=snd.get)  # 粗略：消息多的一方视为「我」
        for rec in build_search_json(msgs, self_id_guess, peer):
            rec["c"] = peer
            rec["h"] = f"{prefix}/聊天记录_{peer}.html".replace("\\", "/")
            data.append(rec)

    cards = []
    for c in contacts:
        lk = c["links"]
        link_html = f'<div class="links">'
        if lk["html"]:
            link_html += f'<a href="{c["folder"]}/{lk["html"]}">💬 聊天记录</a>'
        if lk["report"]:
            link_html += f'<a href="{c["folder"]}/{lk["report"]}">📊 统计报告</a>'
        if lk["epub"]:
            link_html += f'<a href="{c["folder"]}/{lk["epub"]}">📖 EPUB</a>'
        if lk["ics"]:
            link_html += f'<a href="{c["folder"]}/{lk["ics"]}">📅 日历事件</a>'
        link_html += "</div>"
        cards.append(f'<a class="card" href="{c["folder"]}/{lk["html"] or ""}">'
                     f'<div class="n">{esc(c["name"])}</div>'
                     f'<div class="m">{c["count"]} 条消息 · {c["d0"]} ~ {c["d1"]} · 媒体 {c["media"]} 个</div>'
                     f'{link_html}</a>')

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>微信聊天记录导出 · 导航</title>
<style>{NAV_CSS}</style></head><body>
<h1>📁 微信聊天记录导出</h1>
<div class="sub">共 {len(contacts)} 个会话 · 生成于 {datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}</div>
<input id="q" type="search" placeholder="全文搜索所有会话…" autocomplete="off"><div id="qn"></div>
<div id="rs"></div>
{chr(10).join(cards)}
<footer>由「微信聊天记录导出」工具生成 · 数据全部在本地</footer>
<script>{NAV_JS.replace("__DATA__", json.dumps(data, ensure_ascii=False))}</script>
</body></html>"""
    path = os.path.join(out_root, "index.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc)
    return path
