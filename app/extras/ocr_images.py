# -*- coding: utf-8 -*-
r"""图片离线 OCR（Windows 内置 Windows.Media.Ocr，winsdk 驱动，零安装）

run(out_dir) -> OCR 结果 dict（文件名 -> 文本），在 media\图片\ 旁写 <名字>.ocr.txt
winsdk 不可用时自动跳过。
"""
import asyncio
import os


async def _ocr_one(path):
    from winsdk.windows.media.ocr import OcrEngine
    from winsdk.windows.storage import StorageFile, FileAccessMode
    from winsdk.windows.graphics.imaging import BitmapDecoder

    f = await StorageFile.get_file_from_path_async(path)
    stream = await f.open_async(FileAccessMode.READ)
    dec = await BitmapDecoder.create_async(stream)
    bmp = await dec.get_software_bitmap_async()
    engine = OcrEngine.try_create_from_user_profile_languages()
    res = await engine.recognize_async(bmp)
    return res.text or ""


async def _ocr_with_timeout(path, seconds=90):
    return await asyncio.wait_for(_ocr_one(path), timeout=seconds)


def run(out_dir):
    img_dir = os.path.join(out_dir, "media", "图片")
    if not os.path.isdir(img_dir):
        return {"status": "无图片目录，跳过", "results": {}}
    try:
        import winsdk  # noqa: F401
    except ImportError:
        return {"status": "winsdk 未安装，跳过 OCR", "results": {}}
    results = {}
    exts = (".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp")
    for f in sorted(os.listdir(img_dir)):
        if f.endswith(".txt") or not f.lower().endswith(exts):
            continue
        src = os.path.join(img_dir, f)
        out = src + ".ocr.txt"
        if os.path.exists(out):
            results[f] = open(out, encoding="utf-8", errors="ignore").read()
            continue
        try:
            text = asyncio.run(_ocr_with_timeout(src)).strip()
        except Exception as e:
            text = f"（OCR 失败：{e}）"
        with open(out, "w", encoding="utf-8") as f2:
            f2.write(text)
        results[f] = text
    return {"status": f"完成 {len(results)} 张", "results": results}


if __name__ == "__main__":
    import sys
    target_dir = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    ret = run(target_dir)
    print(f"[wechatauto] OCR {ret['status']}")
