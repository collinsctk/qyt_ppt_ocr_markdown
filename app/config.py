import os
from pathlib import Path


class Settings:
    """简单配置收口，方便通过环境变量覆盖。"""

    data_root: Path = Path(os.getenv("DATA_ROOT", "/data"))
    redis_url: str = os.getenv("REDIS_URL", "redis://redis:6379/0")
    ollama_host: str = os.getenv("OLLAMA_HOST", "http://host.docker.internal:11434")
    ollama_api_base: str = os.getenv("OLLAMA_API_BASE", "http://host.docker.internal:11434/v1")
    ocr_model: str = os.getenv("OCR_MODEL", "qwen3-vl:8b")
    ocr_prompt: str = os.getenv(
        "OCR_PROMPT",
        "请识别图片中的所有文字，输出为Markdown格式\n严重注意: 只输出识别到的原始文字, 不要加入任何内容!\n严重注意: 只输出识别到的原始文字, 不要加入任何内容!\n严重注意: 只输出识别到的原始文字, 不要加入任何内容!",
    )
    ocr_timeout: int = int(os.getenv("OCR_TIMEOUT", "600"))
    max_retries: int = int(os.getenv("OCR_MAX_RETRIES", "3"))
    log_level: str = os.getenv("LOG_LEVEL", "INFO")

    def __post_init__(self):
        self.data_root.mkdir(parents=True, exist_ok=True)


settings = Settings()

# 确保必要目录存在
for sub in ["uploads", "pdfs", "slides", "results", "logs"]:
    Path(settings.data_root / sub).mkdir(parents=True, exist_ok=True)
