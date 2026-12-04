# -*- coding: utf-8 -*-
"""聊天统计 + 年度报告（纯标准库，图表用内联 SVG，file:// 双击即看）

generate(msgs, self_id, peer_name, out_dir) -> 统计报告.html 路径
"""
import datetime
import html as _html
import os
import re
from collections import Counter, defaultdict

STOP = set("的了是在我你他她它们这那有就都也不与和或很还又呢吗啊哦嗯呀吧啦嘛么被把让向从到给对但而且所如果因为所以只是不是没有什么怎么这样那样一个我们你们他们以及自己时候可以这个那个现在就是不要知道已经的话着过真的感觉可能应该不会一下有点就是说那个啥嗯嗯哈哈")


def esc(s):
    return _html.escape(str(s or ""))


def _dt(m):
    return datetime.datetime.fromtimestamp(m.get("create_time") or (m.get("sort_seq") or 0) / 1000)


def _word_freq(texts):
    c2, c3 = Counter(), Counter()
    for c in texts:
        for run in re.findall(r"[一-鿿]{2,}", c):
            for i in range(len(run) - 1):
                g = run[i:i + 2]
                if g[0] not in STOP and g[1] not in STOP:
                    c2[g] += 1
            for i in range(len(run) - 2):
                g = run[i:i + 3]
                if not any(ch in STOP for ch in g):
                    c3[g] += 1
    merged = c2 + c3
    return [(w, n) for w, n in merged.most_common(60) if n >= 2][:40]


def _bar_svg(series, w=640, h=150, color="#4a9d5b", label_every=1):
    """series: [(label, value), ...] -> 竖条 SVG"""
    if not series:
        return ""
    mx = max(v for _, v in series) or 1
    bw = max(6, w // len(series) - 2)
    bars = []
    for i, (lab, v) in enumerate(series):
        bh = int(v / mx * (h - 24))
        x = i * (bw + 2)
        bars.append(f'<rect x="{x}" y="{h - bh - 18}" width="{bw}" height="{bh}" fill="{color}" rx="2"><title>{esc(lab)}: {v}</title></rect>')
        if i % label_every == 0:
            bars.append(f'<text x="{x + bw // 2}" y="{h - 4}" font-size="9" fill="#888" text-anchor="middle">{esc(lab)}</text>')
    return f'<svg width="{w}" height="{h}" style="max-width:100%">' + "".join(bars) + "</svg>"


def _heat_svg(by_hour, color="#3f7fbf"):
    mx = max(by_hour.values() or [1]) or 1
    cells = []
    for hh in range(24):
        v = by_hour.get(hh, 0)
        alpha = v / mx
        bg = f"rgba(63,127,191,{0.15 + 0.85 * alpha:.2f})"
        cells.append(f'<div style="flex:1;background:{bg};border-radius:4px;padding:10px 0;text-align:center;font-size:10px;color:#333" title="{hh}点: {v}条">{hh}</div>')
    return '<div style="display:flex;gap:2px">' + "".join(cells) + "</div>"


def compute(msgs, self_id, peer_name):
    by_month = defaultdict(int)
    by_year = defaultdict(int)
    by_hour = Counter()
    by_day = Counter()
    by_sender = Counter()
    by_type = Counter()
    texts = []
    days_set = set()
    for m in msgs:
        dt = _dt(m)
        by_year[dt.year] += 1
        by_month[f"{dt.year}-{dt.month:02d}"] += 1
        by_hour[dt.hour] += 1
        dkey = dt.strftime("%Y-%m-%d")
        by_day[dkey] += 1
        days_set.add(dkey)
        by_sender["我" if m.get("sender_username") == self_id else peer_name] += 1
        by_type[m.get("type") or "?"] += 1
        if m.get("type") == "文本":
            texts.append(m.get("content") or "")
    # 连续聊天最长天数
    streak = cur = 0
    prev = None
    for d in sorted(days_set):
        dd = datetime.date.fromisoformat(d)
        if prev and (dd - prev).days == 1:
            cur += 1
        else:
            cur = 1
        streak = max(streak, cur)
        prev = dd
    ts_all = [m["create_time"] for m in msgs if m.get("create_time")]
    d0 = datetime.datetime.fromtimestamp(ts_all[0]) if ts_all else None
    d1 = datetime.datetime.fromtimestamp(ts_all[-1]) if ts_all else None
    top_day = by_day.most_common(1)[0] if by_day else ("-", 0)
    span_days = (d1.date() - d0.date()).days + 1 if d0 and d1 else 0
    return {
        "total": len(msgs),
        "by_month": sorted(by_month.items()),
        "by_year": sorted(by_year.items()),
        "by_hour": dict(by_hour),
        "by_sender": dict(by_sender),
        "by_type": dict(by_type.most_common()),
        "top_day": top_day,
        "active_days": len(days_set),
        "span_days": span_days,
        "streak": streak,
        "d0": d0.strftime("%Y-%m-%d") if d0 else "?",
        "d1": d1.strftime("%Y-%m-%d") if d1 else "?",
        "top_words": _word_freq(texts),
        "avg": round(len(msgs) / max(len(days_set), 1), 1),
    }


def generate(msgs, self_id, peer_name, out_dir):
    s = compute(msgs, self_id, peer_name)
    month_label_every = max(1, len(s["by_month"]) // 24)
    bars = _bar_svg(s["by_month"], label_every=month_label_every)
    heat = _heat_svg(s["by_hour"])
    max_w = max((n for _, n in s["top_words"]), default=1) or 1
    cloud = " ".join(
        f'<span style="font-size:{12 + int(18 * n / max_w)}px;color:#{"2b6" if n / max_w > 0.66 else "48a" if n / max_w > 0.33 else "888"}">{esc(w)}<sub style="font-size:9px;color:#bbb">{n}</sub></span>'
        for w, n in s["top_words"])
    sender_rows = "".join(
        f'<tr><td>{esc(k)}</td><td>{v}</td><td>{v / s["total"] * 100:.1f}%</td></tr>'
        for k, v in s["by_sender"].items())
    type_rows = "".join(
        f'<tr><td>{esc(k)}</td><td>{v}</td></tr>' for k, v in s["by_type"].items())
    year_cards = "".join(
        f'<div class="yc"><div class="yn">{y}</div><div class="yv">{n}</div><div class="yt">条消息</div></div>'
        for y, n in s["by_year"])

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>与 {esc(peer_name)} 的聊天统计报告</title>
<style>
body{{font-family:"PingFang SC","Microsoft YaHei",sans-serif;background:#f5f6f8;color:#222;max-width:860px;margin:0 auto;padding:24px 16px 60px}}
h1{{font-size:22px}}h2{{font-size:16px;margin:28px 0 10px;border-left:4px solid #4a9d5b;padding-left:8px}}
.sub{{color:#888;font-size:13px;margin-top:6px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin-top:16px}}
.card{{background:#fff;border-radius:10px;padding:14px;box-shadow:0 1px 3px rgba(0,0,0,.06)}}
.card .k{{font-size:12px;color:#999}}.card .v{{font-size:22px;font-weight:600;margin-top:4px}}
.yc{{background:linear-gradient(135deg,#4a9d5b,#3f7fbf);color:#fff;border-radius:10px;padding:14px;text-align:center}}
.yc .yn{{font-size:14px;opacity:.85}}.yc .yv{{font-size:26px;font-weight:700}}.yc .yt{{font-size:11px;opacity:.85}}
.panel{{background:#fff;border-radius:10px;padding:16px;box-shadow:0 1px 3px rgba(0,0,0,.06);overflow-x:auto}}
table{{width:100%;border-collapse:collapse;font-size:13px}}td{{padding:6px 8px;border-bottom:1px solid #eee}}
.cloud{{line-height:2.2}}
footer{{color:#999;font-size:12px;text-align:center;margin-top:30px}}
@media print{{body{{background:#fff}}@page{{size:A4;margin:14mm}}}}
</style></head><body>
<h1>与「{esc(peer_name)}」的聊天统计报告</h1>
<div class="sub">{s["d0"]} ~ {s["d1"]} · 共 {s["total"]} 条消息 · 生成于 {datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}</div>
<div class="cards">
<div class="card"><div class="k">消息总数</div><div class="v">{s["total"]}</div></div>
<div class="card"><div class="k">聊天天数</div><div class="v">{s["active_days"]}<span style="font-size:12px;color:#999"> / {s["span_days"]}天跨度</span></div></div>
<div class="card"><div class="k">日均消息</div><div class="v">{s["avg"]}</div></div>
<div class="card"><div class="k">最长连续聊天</div><div class="v">{s["streak"]}<span style="font-size:12px;color:#999"> 天</span></div></div>
<div class="card"><div class="k">最热闹的一天</div><div class="v" style="font-size:14px">{esc(s["top_day"][0])}<span style="font-size:12px;color:#999"> {s["top_day"][1]}条</span></div></div>
</div>
<h2>📅 年度分布</h2><div class="cards">{year_cards}</div>
<h2>📈 每月消息量</h2><div class="panel">{bars}</div>
<h2>🕐 24 小时活跃时段</h2><div class="panel">{heat}<div class="sub">颜色越深越活跃</div></div>
<h2>👥 双方发言占比</h2><div class="panel"><table><tr><th>说话人</th><th>消息数</th><th>占比</th></tr>{sender_rows}</table></div>
<h2>📦 消息类型</h2><div class="panel"><table><tr><th>类型</th><th>数量</th></tr>{type_rows}</table></div>
<h2>☁️ 高频词（文本消息）</h2><div class="panel cloud">{cloud or "（文本太少，暂无统计）"}</div>
<footer>由「微信聊天记录导出」工具生成 · 数据全部来自本地解密导出，未上传任何服务器</footer>
</body></html>"""
    path = os.path.join(out_dir, "统计报告.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc)
    return path
