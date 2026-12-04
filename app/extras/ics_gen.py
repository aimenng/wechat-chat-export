# -*- coding: utf-8 -*-
"""从聊天文本里提取「带时间的安排」生成日历事件 .ics + .json

启发式：明天/后天/大后天/今晚、周X/下周X、M月D日、D号 + HH:MM/H点（半）/下午H点。
近似时间点在 JSON 里标 approximate: true。
generate(msgs, self_id, peer_name, out_dir) -> (ics 路径, json 路径, 事件数)
"""
import datetime
import json
import os
import re

WEEK = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7}

DAY_SHIFT = {"今天": 0, "今晚": 0, "明天": 1, "明晚": 1, "后天": 2, "大后天": 3}

PAT_DAY_WORD = re.compile("|".join(DAY_SHIFT))
PAT_MONTH_DAY = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?")
PAT_DAY_ONLY = re.compile(r"(\d{1,2})\s*[日号]")
PAT_WEEK = re.compile(r"(下{0,2})周([一二三四五六日天])")
PAT_TIME = re.compile(r"(上午|中午|下午|晚上|傍晚|早上|今晚|明晚)?\s*(\d{1,2})\s*(?::|：|点)\s*(\d{1,2}|半)?\s*分?")

DAY_KEYS = "|".join(DAY_SHIFT)


def _resolve_time(dt, m):
    ampm, hh, mm = m.group(1), int(m.group(2)), m.group(3)
    minute = 30 if mm == "半" else (int(mm) if mm else 0)
    if ampm in ("下午", "晚上", "傍晚", "今晚", "明晚") and hh < 12:
        hh += 12
    if ampm == "中午" and hh < 12:
        hh = 12 if hh in (0, 12) else hh
    if hh > 23 or minute > 59:
        return None
    return dt.replace(hour=hh, minute=minute, second=0)


def extract_events(msgs, self_id, peer_name):
    events = []
    for m in msgs:
        if m.get("type") != "文本":
            continue
        c = m.get("content") or ""
        base = datetime.datetime.fromtimestamp(m.get("create_time") or (m.get("sort_seq") or 0) / 1000)
        who = "我" if m.get("sender_username") == self_id else peer_name
        candidates = []

        dw = PAT_DAY_WORD.search(c)
        md = PAT_MONTH_DAY.search(c)
        wk = PAT_WEEK.search(c)
        day_target = None
        approx = True
        if dw:
            day_target = base + datetime.timedelta(days=DAY_SHIFT[dw.group(0)])
        elif md:
            mo, dy = int(md.group(1)), int(md.group(2))
            try:
                day_target = base.replace(month=mo, day=dy)
                if day_target < base:
                    day_target = day_target.replace(year=base.year + 1)
            except ValueError:
                pass
        elif wk:
            shift = len(wk.group(1)) * 7
            wd = WEEK[wk.group(2)]
            delta = (wd - base.isoweekday()) % 7 + shift
            if delta == 0:
                delta = 7
            day_target = base + datetime.timedelta(days=delta)
        else:
            do = PAT_DAY_ONLY.search(c)
            if do:
                try:
                    day_target = base.replace(day=int(do.group(1)))
                    if day_target < base:
                        nm = (base.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
                        day_target = nm.replace(day=int(do.group(1)))
                except ValueError:
                    pass

        tm = PAT_TIME.search(c)
        if day_target is not None and tm:
            resolved = _resolve_time(day_target, tm)
            if resolved:
                candidates.append((resolved, False))
        elif day_target is not None:
            candidates.append((day_target.replace(hour=9, minute=0), True))
        elif tm:
            resolved = _resolve_time(base, tm)
            if resolved and resolved >= base:
                candidates.append((resolved, False))

        # 只有日期+时间同时出现，或明确日期词，才算「安排」；过滤普通对话（「我3点了」误报可接受）
        for dt, ap in candidates[:1]:
            snippet = re.sub(r"\s+", " ", c).strip()
            events.append({
                "dt": dt.strftime("%Y-%m-%d %H:%M"),
                "who": who,
                "text": snippet[:200],
                "approximate": ap,
                "msg_time": base.strftime("%Y-%m-%d %H:%M"),
            })
    # 去重（同人同时间同文本前缀）
    seen, out = set(), []
    for e in events:
        k = (e["dt"], e["who"], e["text"][:40])
        if k not in seen:
            seen.add(k)
            out.append(e)
    out.sort(key=lambda e: e["dt"])
    return out


def _ics_escape(s):
    return s.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")


def generate(msgs, self_id, peer_name, out_dir):
    events = extract_events(msgs, self_id, peer_name)
    json_path = os.path.join(out_dir, "日历事件.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(events, f, ensure_ascii=False, indent=1)

    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//wechat-chat-export//CN"]
    for i, e in enumerate(events):
        dt = datetime.datetime.strptime(e["dt"], "%Y-%m-%d %H:%M")
        stamp = dt.strftime("%Y%m%dT%H%M%S")
        summary = _ics_escape(e["text"][:40] + ("…" if len(e["text"]) > 40 else ""))
        desc = _ics_escape(f'{e["who"]} 于 {e["msg_time"]} 发送：{e["text"]}' + ("（时间为推测）" if e["approximate"] else ""))
        lines += [
            "BEGIN:VEVENT",
            f"UID:wce-{i}@wechat-chat-export",
            f"DTSTART:{stamp}",
            f"SUMMARY:{summary}",
            f"DESCRIPTION:{desc}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    ics_path = os.path.join(out_dir, "日历事件.ics")
    with open(ics_path, "w", encoding="utf-8") as f:
        f.write("\r\n".join(lines))
    return ics_path, json_path, len(events)
