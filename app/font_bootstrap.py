import os
import subprocess
from pathlib import Path
from urllib.request import urlretrieve

from config import settings

FONTS_TARGET = Path("/usr/share/fonts/truetype/custom")
FONTS_TARGET.mkdir(parents=True, exist_ok=True)

FONTS = [
    (
        "NotoSansSC-Regular.otf",
        "https://github.com/notofonts/noto-cjk/raw/main/Sans/OTF/SimplifiedChinese/NotoSansSC-Regular.otf",
    ),
    (
        "NotoSansTC-Regular.otf",
        "https://github.com/notofonts/noto-cjk/raw/main/Sans/OTF/TraditionalChinese/NotoSansTC-Regular.otf",
    ),
    (
        "NotoSerifSC-Regular.otf",
        "https://github.com/notofonts/noto-cjk/raw/main/Serif/OTF/SimplifiedChinese/NotoSerifSC-Regular.otf",
    ),
]


def ensure_fonts():
    """确保常用中文字体存在，缺少则下载；用于避免 PPT 转图时字体替换。"""
    if not settings.auto_download_fonts:
        return
    downloaded = False
    for filename, url in FONTS:
        target = FONTS_TARGET / filename
        if target.exists():
            continue
        try:
            urlretrieve(url, target)
            downloaded = True
        except Exception:
            # 忽略单个失败，继续
            continue
    if downloaded:
        try:
            subprocess.run(["fc-cache", "-f"], check=False)
        except Exception:
            pass
