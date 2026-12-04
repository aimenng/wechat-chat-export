# -*- coding: utf-8 -*-
r"""语音离线转写（whisper.cpp，可选）

依赖（都没有就跳过并提示，不影响导出）：
  whisper-cli.exe —— 放在 工具夹\tools\whisper\ 下或 PATH 里
  ggml 模型      —— tools\whisper\models\ggml-*.bin（自动挑最小的）
  silk 解码      —— pip install pilk；或 media 里已是 wav/mp3 则直接用

run(out_dir) -> 转写结果 dict（文件名 -> 文本），同时在 media\语音\ 旁写 <名字>.txt
"""
import glob
import os
import shutil
import subprocess
import wave

_MODEL_DIR_HINT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "whisper")


def _find_exe():
    for cand in [os.path.join(_MODEL_DIR_HINT, "whisper-cli.exe"),
                 os.path.join(_MODEL_DIR_HINT, "whisper-cli"),
                 shutil.which("whisper-cli") or ""]:
        if cand and os.path.exists(cand):
            return cand
    return None


def _find_model():
    models = glob.glob(os.path.join(_MODEL_DIR_HINT, "models", "ggml-*.bin"))
    return min(models, key=os.path.getsize) if models else None


def _silk_to_wav(silk_path, wav_path):
    try:
        import pilk  # type: ignore
    except ImportError:
        return False
    pcm_path = silk_path + ".pcm"
    try:
        pilk.decode(silk_path, pcm_path)
        with open(pcm_path, "rb") as f:
            data = f.read()
        with wave.open(wav_path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(data)
        return True
    except Exception:
        return False
    finally:
        if os.path.exists(pcm_path):
            os.remove(pcm_path)


def _whisper(exe, model, wav_path):
    out_base = wav_path + ".whisper"
    cmd = [exe, "-m", model, "-f", wav_path, "-l", "zh", "-nt", "-of", out_base]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    txt_file = out_base + ".txt"
    if os.path.exists(txt_file):
        return open(txt_file, encoding="utf-8", errors="ignore").read().strip()
    return (proc.stdout or "").strip()


def run(out_dir):
    voice_dir = os.path.join(out_dir, "media", "语音")
    if not os.path.isdir(voice_dir):
        return {"status": "无语音目录，跳过", "results": {}}
    exe, model = _find_exe(), _find_model()
    if not exe or not model:
        return {"status": f"未检测到 whisper.cpp（exe={'有' if exe else '无'}，model={'有' if model else '无'}），"
                          f"可放入 tools\\whisper\\ 后重跑 --transcribe", "results": {}}
    results = {}
    for f in sorted(os.listdir(voice_dir)):
        if f.endswith(".txt"):
            continue
        src = os.path.join(voice_dir, f)
        txt_out = src + ".txt"
        if os.path.exists(txt_out):
            results[f] = open(txt_out, encoding="utf-8", errors="ignore").read()
            continue
        ext = os.path.splitext(f)[1].lower()
        wav = None
        if ext == ".silk":
            wav = src + ".wav"
            if not _silk_to_wav(src, wav):
                wav = None
        elif ext in (".wav", ".mp3"):
            wav = src
        if not wav:
            results[f] = "（无法解码：silk 需要 pip install pilk）"
            continue
        try:
            text = _whisper(exe, model, wav) or "（无识别结果）"
        except Exception as e:
            text = f"（转写失败：{e}）"
        with open(txt_out, "w", encoding="utf-8") as f2:
            f2.write(text)
        results[f] = text
        if wav != src and os.path.exists(wav):
            os.remove(wav)
    return {"status": f"完成 {len(results)} 条", "results": results}


if __name__ == "__main__":
    import sys
    target_dir = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    ret = run(target_dir)
    print(f"[wechatauto] 语音转写 {ret['status']}")
