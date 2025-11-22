import hashlib
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Iterable, List, Tuple

from glob import glob
from PIL import Image, ImageDraw, ImageFont
from config import settings

# 默认提示词，支持被环境变量覆盖
DEFAULT_PROMPT = settings.ocr_prompt

def stream_md5(file_obj, chunk_size: int = 1024 * 1024) -> str:
    """流式计算 MD5，适合大文件。"""
    md5 = hashlib.md5()
    while True:
        chunk = file_obj.read(chunk_size)
        if not chunk:
            break
        md5.update(chunk)
    return md5.hexdigest()


def run_command(cmd: List[str], timeout: int = 600) -> Tuple[int, str, str]:
    """执行外部命令，返回 (code, stdout, stderr)。"""
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )
    return proc.returncode, proc.stdout, proc.stderr


def append_log(job_id: str, message: str, base_dir: Path) -> None:
    """为某个任务追加日志行，附带时间戳。"""
    ts = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    log_dir = Path(base_dir) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / f"{job_id}.log").open("a", encoding="utf-8") as f:
        f.write(f"[{ts}] {message}\n")


def _prompt_path(base_dir: Path) -> Path:
    cfg_dir = Path(base_dir) / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    return cfg_dir / "prompt.txt"


def get_prompt_text(base_dir: Path, default: str = DEFAULT_PROMPT) -> str:
    """读取全局提示词，不存在则返回默认。"""
    p = _prompt_path(base_dir)
    if p.exists():
        try:
            return p.read_text(encoding="utf-8").strip() or default
        except Exception:  # noqa: BLE001
            return default
    return default


def set_prompt_text(base_dir: Path, text: str) -> None:
    """保存全局提示词。"""
    p = _prompt_path(base_dir)
    p.write_text(text.strip(), encoding="utf-8")


def _find_font_path() -> str | None:
    """尽量找到合适的中文字体路径，否则返回 None。"""
    # 优先使用用户指定的字体路径/文件名
    if settings.watermark_font:
        # 若提供的是绝对路径或相对路径
        user_path = Path(settings.watermark_font)
        if user_path.exists():
            return str(user_path)
        # 若提供的是文件名，则在常见目录搜索
        for p in glob(f"/data/fonts/{settings.watermark_font}") + glob(
            f"/usr/share/fonts/**/{settings.watermark_font}", recursive=True
        ):
            return p
    candidates = []
    # 优先尝试微软雅黑系列（如用户挂载了 Windows 字体）
    candidates += glob("/data/fonts/*msyh*") + glob("/usr/share/fonts/**/msyh*.*", recursive=True)
    candidates += glob("/data/fonts/*YaHei*") + glob("/usr/share/fonts/**/YaHei*.*", recursive=True)
    candidates += glob("/data/fonts/*.ttf") + glob("/data/fonts/*.otf")
    candidates += glob("/usr/share/fonts/truetype/custom/*.ttf") + glob("/usr/share/fonts/truetype/custom/*.otf")
    candidates += glob("/usr/share/fonts/opentype/noto/*.otf") + glob("/usr/share/fonts/opentype/noto/*.ttc")
    candidates += glob("/usr/share/fonts/truetype/noto/*.ttf") + glob("/usr/share/fonts/truetype/noto/*.ttc")
    candidates += glob("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    for path in candidates:
        if Path(path).exists():
            return path
    return None


def apply_watermark(
    image_path: Path,
    text: str,
    out_path: Path,
    angle: int,
    spacing: int,
    opacity: int,
) -> None:
    """在图片上铺满斜向水印，并输出为高质量 PNG。"""
    base = Image.open(image_path).convert("RGBA")
    watermark_layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(watermark_layer)

    font_size = int(min(base.size) * 0.06)
    font_path = _find_font_path()
    if font_path:
        try:
            font = ImageFont.truetype(font_path, font_size)
        except Exception:
            font = ImageFont.load_default()
    else:
        font = ImageFont.load_default()

    try:
        bbox = draw.textbbox((0, 0), text, font=font)
        text_w, text_h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    except Exception:  # Pillow 旧版兼容
        text_w, text_h = draw.textsize(text, font=font)
    # 增加内边距防止旋转后裁切
    pad = max(4, font_size // 3)
    tmp = Image.new("RGBA", (text_w + pad * 2, text_h + pad * 2), (0, 0, 0, 0))
    # 实心字，提高清晰度；如需要空心可调小 stroke
    ImageDraw.Draw(tmp).text(
        (pad, pad),
        text,
        font=font,
        fill=(40, 40, 40, max(opacity, 120)),
        stroke_width=0,
    )
    rotated = tmp.rotate(angle, expand=1)
    rw, rh = rotated.size

    step_x = max(rw + spacing, int(rw * 1.2))
    step_y = max(rh + spacing, int(rh * 1.2))
    # 交错排列，减少重叠
    row_idx = 0
    for y in range(-step_y, base.size[1] + step_y, step_y):
        offset_x = 0 if row_idx % 2 == 0 else step_x // 2
        for x in range(-step_x + offset_x, base.size[0] + step_x, step_x):
            watermark_layer.paste(rotated, (x, y), rotated)
        row_idx += 1

    watermarked = Image.alpha_composite(base, watermark_layer)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    watermarked.convert("RGB").save(out_path, format="PNG", quality=98)
