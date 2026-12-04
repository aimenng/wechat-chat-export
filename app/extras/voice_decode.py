# -*- coding: utf-8 -*-
r"""语音 silk → MP3 解码（默认自动执行，无需外部 Python 依赖）

链路：silk_v3_decoder.exe（tools\silk\，预编译）解成 24000Hz 16bit mono PCM
      → ffmpeg（PATH 或 tools\ffmpeg\）转 MP3（libmp3lame）。
两个 exe 任一缺失则跳过并提示，不影响导出。

run(out_dir) -> dict（原 silk 文件名 -> mp3 文件名/错误信息）
"""
import os
import shutil
import subprocess

_TOOLKIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _find_decoder():
    cand = os.path.join(_TOOLKIT, "tools", "silk", "silk_v3_decoder.exe")
    return cand if os.path.exists(cand) else shutil.which("silk_v3_decoder")


def _find_ffmpeg():
    local = os.path.join(_TOOLKIT, "tools", "ffmpeg", "ffmpeg.exe")
    if os.path.exists(local):
        return local
    return shutil.which("ffmpeg")


def _silk_to_mp3(decoder, ffmpeg, src, dst):
    """silk -> pcm -> mp3。微信 silk 为 24000Hz 16bit mono（实测校验）。"""
    pcm = src + ".decode.pcm"
    try:
        r = subprocess.run([decoder, src, pcm], capture_output=True, timeout=120)
        if not os.path.exists(pcm) or os.path.getsize(pcm) == 0:
            return False, f"decoder 未产出 pcm（rc={r.returncode}）"
        r2 = subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", pcm,
             "-codec:a", "libmp3lame", "-b:a", "128k", "-ar", "24000", dst],
            capture_output=True, timeout=120)
        if os.path.exists(dst) and os.path.getsize(dst) > 100:
            return True, None
        return False, f"ffmpeg 转码失败（rc={r2.returncode}）"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    finally:
        if os.path.exists(pcm):
            try:
                os.remove(pcm)
            except OSError:
                pass


def run(out_dir):
    voice_dir = os.path.join(out_dir, "media", "语音")
    if not os.path.isdir(voice_dir):
        return {"status": "无语音目录，跳过", "results": {}}
    silks = [f for f in sorted(os.listdir(voice_dir)) if f.endswith(".silk")]
    if not silks:
        return {"status": "无 silk 文件，跳过", "results": {}}
    decoder, ffmpeg = _find_decoder(), _find_ffmpeg()
    if not decoder or not ffmpeg:
        return {"status": f"缺解码工具（silk_v3_decoder={'有' if decoder else '无'}，"
                          f"ffmpeg={'有' if ffmpeg else '无'}），"
                          f"silk 原件保留；把工具放进 tools\\silk / tools\\ffmpeg 或 PATH 后重跑",
                "results": {}}
    results = {}
    for f in silks:
        src = os.path.join(voice_dir, f)
        dst = src[:-5] + ".mp3"  # .silk -> .mp3
        if os.path.exists(dst) and os.path.getsize(dst) > 100:
            results[f] = os.path.basename(dst)
            continue
        ok, err = _silk_to_mp3(decoder, ffmpeg, src, dst)
        results[f] = os.path.basename(dst) if ok else f"（解码失败：{err}）"
    done = sum(1 for v in results.values() if v.endswith(".mp3"))
    return {"status": f"完成 {done}/{len(silks)} 条转 MP3", "results": results}


if __name__ == "__main__":
    import sys
    target_dir = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    ret = run(target_dir)
    print(f"[wechatauto] 语音解码 {ret['status']}")
