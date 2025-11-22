import os
from pathlib import Path

from dotenv import load_dotenv

# 加载根目录的 .env（容器内由 env_file 注入，load_dotenv 兼容本地开发）
load_dotenv(dotenv_path=Path(__file__).resolve().parent.parent / ".env", override=False)


class Settings:
    """配置收口，支持 .env 覆盖。"""

    def __init__(self):
        self.data_root: Path = Path(os.getenv("DATA_ROOT", "/data"))
        self.redis_url: str = os.getenv("REDIS_URL", "redis://redis:6379/0")

        # OCR/vLLM 访问地址与密钥
        self.ocr_api_base: str = os.getenv("OCR_API_BASE") or os.getenv("OLLAMA_HOST", "http://host.docker.internal:11434")
        self.ocr_api_key: str = os.getenv("OCR_API_KEY", "EMPTY")

        self.ocr_model: str = os.getenv("OCR_MODEL", "qwen3-vl:8b")
        self.ocr_prompt: str = os.getenv(
            "OCR_PROMPT",
            "请识别图片中的所有文字，输出为Markdown格式\n严重注意: 只输出识别到的原始文字, 不要加入任何内容!\n严重注意: 只输出识别到的原始文字, 不要加入任何内容!\n严重注意: 只输出识别到的原始文字, 不要加入任何内容!",
        )
        self.ocr_timeout: int = int(os.getenv("OCR_TIMEOUT", "600"))
        self.max_retries: int = int(os.getenv("OCR_MAX_RETRIES", "3"))
        self.log_level: str = os.getenv("LOG_LEVEL", "INFO")
        self.watermark_text: str = os.getenv("WATERMARK_TEXT", "CONFIDENTIAL · 乾颐堂")
        self.watermark_opacity: int = int(os.getenv("WATERMARK_OPACITY", "80"))  # 0-255
        self.watermark_spacing: int = int(os.getenv("WATERMARK_SPACING", "140"))
        self.watermark_angle: int = int(os.getenv("WATERMARK_ANGLE", "35"))
        self.watermark_font: str | None = os.getenv("WATERMARK_FONT")  # 允许指定字体文件路径或文件名
        self.auto_download_fonts: bool = os.getenv("AUTO_DOWNLOAD_FONTS", "true").lower() == "true"
        self.image_dpi: int = int(os.getenv("IMAGE_DPI", "300"))  # PDF->PNG 的清晰度

        # 确保目录存在
        self.data_root.mkdir(parents=True, exist_ok=True)
        for sub in ["uploads", "pdfs", "slides", "results", "logs", "watermarked"]:
            Path(self.data_root / sub).mkdir(parents=True, exist_ok=True)


settings = Settings()
