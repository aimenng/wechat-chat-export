# -*- coding: utf-8 -*-
"""微信聊天记录导出（一体化入口）

用法：
    python export_chat.py --target <联系人>                 # 昵称/微信号/备注任一即可
    python export_chat.py --target <联系人> --wechat <数据目录> --out <输出目录>
    python export_chat.py --target <联系人> --incremental   # 增量导出（记忆游标）
    python export_chat.py --target <联系人> --epub --ics --ocr

流程：提取密钥(SQLCipher4 全套库) -> 定位联系人 -> 拉取全量消息(跨分片去重)
      -> 还原媒体(dat图/silk语音/mp4/文件) -> 语音自动转MP3 -> 数据 JSON
      -> HTML -> 统计报告 -> 导航页
输出：导出/<昵称_微信号>/
      ├─ 分享包/   可整个分享：聊天记录.html + media/ + EPUB/统计/日历/OCR文本
      └─ _private/ 不外发：meta.json + media_map.json + .export_state.json
                   + messages.json(原始XML) + 脱敏映射 + wce-search.sqlite
密钥缓存：<工具夹>\\keys\\<账号目录>.json（勿删，删了下次需重新从运行中微信提取）
"""
import argparse
import collections
import datetime
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

import html_renderer
from extras import anonymize, ics_gen, search_tools, stats_report
from wechatauto.db import WeChatDB, auto_detect_db_dir
from wechatauto.media import MediaDownloader

MEDIA_TYPES = {"图片", "视频", "语音", "表情包", "动画表情"}
CARD_TYPE_NAMES = {"文件", "文件/链接/卡片"}


def _pick_account_dir(root):
    """root 可能为数据根目录（含多个账号）或账号目录本身（含 db_storage）。"""
    if os.path.isdir(os.path.join(root, "db_storage")):
        return root
    cands = []
    for name in os.listdir(root):
        p = os.path.join(root, name)
        if os.path.isdir(p) and os.path.isdir(os.path.join(p, "db_storage")):
            try:
                mt = max(os.path.getmtime(os.path.join(r, f))
                         for r, _d, fs in os.walk(os.path.join(p, "db_storage"))
                         for f in fs if f.endswith(".db"))
            except ValueError:
                mt = os.path.getmtime(p)
            cands.append((mt, p))
    if not cands:
        raise RuntimeError(f"在 {root} 下没找到含 db_storage 的账号目录")
    return max(cands)[1]


def _contact_alias(db, peer_id):
    """search_contact 不返回 alias 时，走解密通道直查 contact.db 兜底。"""
    try:
        rel = next((r for r, _p, _s in db._db_files
                    if os.path.basename(r).lower() == "contact.db"), None)
        if not rel:
            return None
        con = db._open(rel)
        try:
            row = con.execute("SELECT alias FROM contact WHERE username=?", (peer_id,)).fetchone()
        finally:
            con.close()
        return (row[0] or None) if row else None
    except Exception:
        return None


def _resolve_folder(out_root, peer_id, nick, alias, anonymized=False):
    """复用已有导出文件夹：_private/meta.json 按 username 匹配 > 昵称前缀匹配 > 新建。
    脱敏模式下文件夹不暴露昵称。兼容旧结构（meta.json 在根目录）。"""
    if anonymized:
        return "匿名会话_" + hashlib.md5(peer_id.encode()).hexdigest()[:6]
    if os.path.isdir(out_root):
        dirs = [n for n in sorted(os.listdir(out_root)) if os.path.isdir(os.path.join(out_root, n))]
        for name in dirs:
            for meta in (os.path.join(out_root, name, "_private", "meta.json"),
                         os.path.join(out_root, name, "meta.json")):
                if os.path.exists(meta):
                    try:
                        if json.load(open(meta, encoding="utf-8")).get("username") == peer_id:
                            return name
                    except Exception:
                        pass
        for name in dirs:
            if name.startswith(f"{nick}_"):
                return name
    return f"{nick}_{alias}"


_DAT_INDEX = None


def _build_dat_index(md, peer_id):
    """会话级旧格式 .dat 索引：内容 md5 -> 解密字节。

    老消息的图片/表情 .dat（如 <md5>_W.dat，单字节 XOR）文件名与消息行 md5
    不对应，只能靠解密后内容 md5 钩回消息行。懒构建一次全局复用。
    """
    global _DAT_INDEX
    if _DAT_INDEX is not None:
        return _DAT_INDEX
    from wechatauto.media import strip_container_footer
    idx = {}
    base = os.path.join(md.db.account_dir, "msg", "attach", md._chat_md5(peer_id))
    if os.path.isdir(base):
        for root, _dirs, files in os.walk(base):
            for f in files:
                if not f.endswith(".dat"):
                    continue
                p = os.path.join(root, f)
                try:
                    raw = open(p, "rb").read()
                except OSError:
                    continue
                data = None
                for cand in (0x10, 0x88, 0x30, 0xFF, 0xE9):
                    out = bytes(b ^ cand for b in raw)
                    if out[:3] == b"\xff\xd8\xff" or out[:4] in (b"\x89PNG", b"GIF8", b"wxgf"):
                        data = out
                        break
                if not data:
                    continue
                idx.setdefault(hashlib.md5(data).hexdigest(), data)
                trimmed, _footer = strip_container_footer(data)
                if trimmed != data:
                    idx.setdefault(hashlib.md5(trimmed).hexdigest(), trimmed)
    _DAT_INDEX = idx
    return idx


def _dat_lookup(md, peer_id, msg, save_dir):
    """按消息 XML 里的 32hex（md5/originsourcemd5 等）在内容索引里找回媒体。"""
    xml = msg.get("content") or ""
    idx = _build_dat_index(md, peer_id)
    for x in re.findall(r"([0-9a-fA-F]{32})", xml):
        data = idx.get(x.lower())
        if not data:
            continue
        os.makedirs(save_dir, exist_ok=True)
        if data[:4] == b"wxgf":
            jpg = None
            try:
                jpg = md._wxgf_to_jpg(data)
            except Exception:
                jpg = None
            if jpg:
                path = os.path.join(save_dir, x + ".jpg")
                with open(path, "wb") as f:
                    f.write(jpg)
                return path
            path = os.path.join(save_dir, x + ".wxgf")
            with open(path, "wb") as f:
                f.write(data)
            return path
        ext = ".gif" if data[:4] == b"GIF8" else (".png" if data[:4] == b"\x89PNG" else ".jpg")
        path = os.path.join(save_dir, x + ext)
        with open(path, "wb") as f:
            f.write(data)
        return path
    return None


def _download_emoji(md, peer_id, msg, save_dir):
    """动画表情/表情包（type 47）：走内容 md5 索引（文件名与行 md5 不对应）。"""
    return _dat_lookup(md, peer_id, msg, save_dir)


def _download_one(md, peer_id, lid, media_type, shard, tmp_dir, msg):
    """按类型精确分发下载（download_media 分发器不接 shard 且不处理表情包）。"""
    if media_type == "图片":
        path = md.download_image(peer_id, lid, tmp_dir, shard=shard)
        if not path:
            path = _dat_lookup(md, peer_id, msg, tmp_dir)  # 老格式 _W.dat 内容索引兜底
        return path
    if media_type == "语音":
        return md.download_voice(peer_id, lid, tmp_dir, shard=shard)
    if media_type == "视频":
        return md.download_video(peer_id, lid, tmp_dir, shard=shard)
    if media_type == "文件":
        return md.download_file(peer_id, lid, tmp_dir, shard=shard)
    if media_type in ("表情包", "动画表情"):
        return _download_emoji(md, peer_id, msg, tmp_dir)
    return None


def run_cmd(cmd, cwd):
    """在独立子进程里跑 extras 模块（隔离 winsdk/WinRT 事件循环冲突）。"""
    import subprocess
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"  # 子进程 stdout 用 utf-8，与父进程解码一致
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=900, env=env)
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        return -1, "", "子进程超时（900s），已自动终止"
    except Exception as e:
        return -2, "", f"子进程启动失败：{e}"


def _save_state(out_dir, msgs):
    max_seq = max((m.get("sort_seq") or 0) for m in msgs) if msgs else 0
    state = {"last_sort_seq": max_seq, "last_run": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    with open(os.path.join(out_dir, ".export_state.json"), "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)


def main():
    ap = argparse.ArgumentParser(description="微信聊天记录导出（本地解密，全类型）")
    ap.add_argument("--target", required=True, help="联系人：微信号 / 昵称 / 备注")
    ap.add_argument("--wechat", default=None, help="微信数据根目录或账号目录（缺省时自动检测）")
    ap.add_argument("--out", default=None, help="输出根目录（默认 工具夹同级「导出」）")
    ap.add_argument("--no-media", action="store_true", help="跳过媒体下载（只导消息+HTML）")
    ap.add_argument("--incremental", action="store_true", help="增量导出（按游标只拉新消息，再整体重渲染）")
    ap.add_argument("--anonymize", action="store_true", help="脱敏导出（名称代号化+PII模糊化）")
    ap.add_argument("--burn-map", action="store_true", help="脱敏后销毁映射文件（配合 --anonymize）")
    ap.add_argument("--embed-media", action="store_true", help="媒体内嵌 HTML（base64 单文件，体积大）")
    ap.add_argument("--epub-embed", action="store_true", help="EPUB 内嵌全部媒体（体积大；默认链接版不打包媒体）")
    ap.add_argument("--ocr", action="store_true", help="图片离线 OCR（Windows 内置）")
    ap.add_argument("--transcribe", action="store_true", help="语音离线转写（whisper.cpp，缺失自动跳过）")
    ap.add_argument("--epub", action="store_true", help="生成 EPUB 电子书")
    ap.add_argument("--ics", action="store_true", help="提取日历事件（.ics/.json）")
    ap.add_argument("--no-report", action="store_true", help="跳过统计报告（默认生成）")
    ap.add_argument("--no-nav", action="store_true", help="跳过导出目录导航页（默认生成）")
    args = ap.parse_args()
    wechat_dir = args.wechat or auto_detect_db_dir()
    if not wechat_dir:
        ap.error("未自动找到微信数据目录，请用 --wechat 指定微信设置里的存储位置")

    toolkit_dir = os.path.dirname(os.path.abspath(__file__))
    out_root = args.out or os.path.join(os.path.dirname(toolkit_dir), "导出")
    os.makedirs(out_root, exist_ok=True)

    # 便携版：export_chat.py 在 app\ 下，密钥/缓存放包根（与 runtime/ 同级）
    pkg_root = os.path.dirname(toolkit_dir)
    if os.path.isdir(os.path.join(pkg_root, "runtime")):
        keys_dir = os.path.join(pkg_root, "keys")
    else:
        keys_dir = os.path.join(toolkit_dir, "keys")

    print(f"[1/8] 连接微信数据库并提取密钥 …")
    account_dir = _pick_account_dir(wechat_dir)
    account_root, account_name = os.path.dirname(account_dir), os.path.basename(account_dir)
    keys_file = os.path.join(keys_dir, account_name + ".json")
    os.makedirs(keys_dir, exist_ok=True)
    db = WeChatDB(account_root, keys_file, None, account_name)  # 新版 __init__ 内自动 _load_or_extract_keys
    db._save_keys()
    md = MediaDownloader(db)

    print(f"[2/8] 定位联系人：{args.target}")
    hits = db.search_contact(args.target)
    if not hits:
        print(f"  ✗ 找不到联系人「{args.target}」（试试昵称/备注/微信号）")
        return
    c = hits[0]
    if len(hits) > 1:
        print(f"  ! 匹配到 {len(hits)} 个，取第一个：{hits}")
    peer_id = c["username"]
    nick = c.get("nick_name") or peer_id
    alias = c.get("alias") or _contact_alias(db, peer_id) or peer_id
    print(f"  ✓ {nick}（{peer_id}，微信号 {alias if alias != peer_id else '—'}，备注 {c.get('remark') or '—'}）")

    print(f"[3/8] 拉取消息 …")
    raw, off = [], 0
    for _ in range(200):  # 分页拉全量（新版 API 严格 limit），安全上限 200 页
        page = db.get_messages(peer_id, limit=100, offset=off)
        if not page:
            break
        raw.extend(page)
        off += 100
        if len(page) < 100:
            break
    print(f"  raw={len(raw)} 条")
    uniq, seen = {}, set()
    for m in raw:
        k = (m.get("sort_seq"), (m.get("content") or "")[:120])
        if k not in seen:
            seen.add(k)
            uniq[id(m)] = m
    new_msgs = sorted(uniq.values(), key=lambda x: x.get("sort_seq") or 0)

    # 增量合并。目录分两层：分享包（可整个外发）+ _private（配置/密钥映射/原始XML，不外发）
    folder = _resolve_folder(out_root, peer_id, nick, alias, anonymized=args.anonymize)
    out_dir = os.path.join(out_root, folder)          # 会话根目录
    share_dir = os.path.join(out_dir, "分享包")        # 可分享：HTML+media+EPUB+统计+日历
    priv_dir = os.path.join(out_dir, "_private")       # 不外发：meta/map/state/原始JSON/索引
    os.makedirs(share_dir, exist_ok=True)
    os.makedirs(priv_dir, exist_ok=True)
    with open(os.path.join(priv_dir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump({"username": peer_id, "nick": nick, "alias": alias,
                   "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}, f, ensure_ascii=False)
    msgs_file = os.path.join(priv_dir, "messages.json")
    if args.incremental and os.path.exists(msgs_file):
        old_msgs = json.load(open(msgs_file, encoding="utf-8"))
        old_keys = {(m.get("sort_seq"), (m.get("content") or "")[:120]) for m in old_msgs}
        fresh = [m for m in new_msgs if (m.get("sort_seq"), (m.get("content") or "")[:120]) not in old_keys]
        print(f"  增量模式：已有 {len(old_msgs)} 条，新增 {len(fresh)} 条")
        msgs = sorted(old_msgs + fresh, key=lambda x: x.get("sort_seq") or 0)
    else:
        msgs = new_msgs
    print(f"  合计 {len(msgs)} 条（跨分片去重后）")
    if not msgs:
        print("  没有可导出的消息"); return
    print(f"  时间范围：{datetime.datetime.fromtimestamp(msgs[0]['create_time'])} ~ "
          f"{datetime.datetime.fromtimestamp(msgs[-1]['create_time'])}")

    snd = collections.Counter(m.get("sender_username") for m in msgs if m.get("sender_username"))
    self_id = max((u for u in snd if u != peer_id), key=lambda u: snd[u], default=None)
    print(f"  己方账号：{self_id}")

    print(f"[4/8] 还原媒体 …")
    media_dir = os.path.join(share_dir, "media")     # 媒体进分享包
    map_file = os.path.join(priv_dir, "media_map.json")
    media_map, stat = [], {"ok": 0, "missing": 0, "skipped": 0}
    if os.path.exists(map_file):
        media_map = json.load(open(map_file, encoding="utf-8"))
        # 兼容性兜底：把绝对路径锚定回当前分享包（跨目录迁移后旧路径可能失效）
        media_prefix = os.path.join(os.path.abspath(media_dir), "")
        for r in media_map:
            for k in ("path", "path_mp3"):
                p = r.get(k)
                if p and os.path.isabs(p) and not os.path.exists(p):
                    i = p.replace("\\", "/").find("/media/")
                    if i >= 0:
                        cand = os.path.normpath(media_prefix + p.replace("\\", "/")[i + len("/media/"):])
                        if os.path.exists(cand):
                            r[k] = cand
        done = {(r["local_id"], r["shard"]) for r in media_map}
        todo = [m for m in msgs if (m.get("local_id"), m.get("shard")) not in done]
    else:
        todo = msgs
    if args.no_media:
        print("  （--no-media：跳过）")
    else:
        for m in todo:
            ty = m.get("type") or ""
            lid = m.get("local_id")
            shard = m.get("shard")
            media_type = None
            if ty in MEDIA_TYPES:
                media_type = ty
            elif ty in CARD_TYPE_NAMES and "<type>6</type>" in (m.get("content") or ""):
                media_type = "文件"
            if not media_type or lid is None or shard is None:
                stat["skipped"] += 1
                continue
            try:
                saved = _download_one(md, peer_id, lid, media_type, shard, os.path.join(media_dir, "_tmp"), m)
            except Exception as e:
                print(f"  ✗ lid={lid} shard={shard} {media_type} 下载出错：{e}")
                saved = None
            if not saved:
                stat["missing"] += 1
                continue
            kind = "表情包" if media_type in ("表情包", "动画表情") else media_type
            cat_dir = os.path.join(media_dir, kind)
            os.makedirs(cat_dir, exist_ok=True)
            if os.path.isdir(saved):
                subdir, fname = saved, os.listdir(saved)[0]
                src = os.path.join(subdir, fname)
            else:
                src, fname = saved, os.path.basename(saved)
            dst = os.path.join(cat_dir, f"{m.get('sort_seq', 0):016d}_{fname}")
            os.replace(src, dst)
            if os.path.isdir(saved):
                try:
                    os.rmdir(saved)
                except OSError:
                    pass
            media_map.append({"local_id": lid, "shard": shard, "sort_seq": m.get("sort_seq"),
                              "time": datetime.datetime.fromtimestamp(m["create_time"]).strftime("%Y-%m-%d %H:%M:%S"),
                              "type": media_type, "path": os.path.abspath(dst)})
            stat["ok"] += 1
        print(f"  媒体：新增 {stat['ok']} 个，本机未同步 {stat['missing']} 条，跳过 {stat['skipped']} 条")

    print(f"[5/8] 数据 JSON（_private，含原始XML，不外发）…")
    msgs_out, mapping, display = msgs, None, {"self": "我", "peer": nick}
    if args.anonymize:
        msgs_out, mapping, display = anonymize.apply(msgs, self_id, peer_id)
    with open(msgs_file, "w", encoding="utf-8") as f:
        json.dump(msgs_out, f, ensure_ascii=False, indent=1)
    with open(map_file, "w", encoding="utf-8") as f:
        json.dump(media_map, f, ensure_ascii=False, indent=1)
    search_tools.build_fts_sqlite(msgs_out, display["self"] if args.anonymize else self_id,
                                  display["peer"], priv_dir)
    _save_state(priv_dir, msgs_out)
    print(f"  ✓ _private/messages.json / media_map.json / wce-search.sqlite / .export_state.json")
    if args.anonymize:
        if args.burn_map:
            print("  ✓ 脱敏映射已销毁（--burn-map）")
        else:
            with open(os.path.join(priv_dir, "anonymization-map.json"), "w", encoding="utf-8") as f:
                json.dump(mapping, f, ensure_ascii=False, indent=1)
            print("  ✓ 脱敏映射 _private/anonymization-map.json（销毁它=彻底匿名）")

    print(f"[6/8] 语音转 MP3 + HTML …")
    # 语音 silk→MP3（默认自动，子进程隔离）
    code, out, err = run_cmd([sys.executable, "-m", "extras.voice_decode", share_dir], toolkit_dir)
    tail = out.strip().splitlines()[-1] if out.strip() else (err.strip().splitlines()[-1] if err.strip() else "")
    print(f"  {'✓' if code == 0 else '!'} 语音解码（子进程 rc={code}）：{tail}")
    # media_map 里语音路径改写为 mp3（HTML/EPUB 优先引用可播放格式）
    for r in media_map:
        if r.get("type") == "语音" and r.get("path", "").endswith(".silk"):
            mp3 = r["path"][:-5] + ".mp3"
            if os.path.exists(mp3):
                r["path_mp3"] = os.path.abspath(mp3)
    # path_mp3 补在初始写盘之后，这里回写一次保证字段持久化
    with open(map_file, "w", encoding="utf-8") as f:
        json.dump(media_map, f, ensure_ascii=False, indent=1)

    html_path = html_renderer.render(msgs_out, media_map, share_dir,
                                     display["self"] if args.anonymize else self_id,
                                     display["peer"], peer_id if not args.anonymize else display["peer"],
                                     embed_media=args.embed_media)
    print("  " + html_renderer.verify(html_path, share_dir))

    print(f"[7/8] 统计报告 / 附加产物（均入分享包）…")
    if not args.no_report:
        print(f"  ✓ {stats_report.generate(msgs_out, display['self'] if args.anonymize else self_id, display['peer'], share_dir)}")
    if args.epub:
        from extras import epub_gen
        print(f"  ✓ {epub_gen.generate(msgs_out, media_map, display['self'] if args.anonymize else self_id, display['peer'], share_dir, embed=args.epub_embed)}")
    if args.ics:
        ics_path, _jp, n = ics_gen.generate(msgs_out, display['self'] if args.anonymize else self_id, display['peer'], share_dir)
        print(f"  ✓ {ics_path}（{n} 个事件）")
    if args.ocr:
        code, out, err = run_cmd([sys.executable, "-m", "extras.ocr_images", share_dir], toolkit_dir)
        tail = out.strip().splitlines()[-1] if out.strip() else (err.strip().splitlines()[-1] if err.strip() else "")
        print(f"  {'✓' if code == 0 else '!'} OCR（子进程 rc={code}）：{tail}")
    if args.transcribe:
        code, out, err = run_cmd([sys.executable, "-m", "extras.voice_transcribe", share_dir], toolkit_dir)
        tail = out.strip().splitlines()[-1] if out.strip() else (err.strip().splitlines()[-1] if err.strip() else "")
        print(f"  {'✓' if code == 0 else '!'} 语音转写（子进程 rc={code}）：{tail}")

    print(f"[8/8] 导出目录导航页 …")
    if not args.no_nav:
        print(f"  ✓ {search_tools.render_nav(out_root)}")

    print(f"\n完成 → {out_dir}")
    print(f"  分享包（可整个外发）：{share_dir}")
    print(f"  双击打开：{html_path}")
    print(f"  隐私配置（勿外发）：{priv_dir}")
    print(f"  导航首页：{os.path.join(out_root, 'index.html')}")


if __name__ == "__main__":
    main()
