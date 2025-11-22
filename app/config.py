import os
from pathlib import Path


class Settings:
    """简单配置收口，方便通过环境变量覆盖。"""

    data_root: Path = Path(os.getenv("DATA_ROOT", "/data"))
    redis_url: str = os.getenv("REDIS_URL", "redis://redis:6379/0")
    
    # 兼容 Ollama 和 vLLM
    # 如果使用 vLLM，OLLAMA_HOST 应设为 vLLM 的 API Base URL，如 "http://192.168.1.100:9090/v1"
    # 为了命名惯用性，保留 OLLAMA_HOST 变量名，但实际上它现在是 "OCR_API_BASE"
    ocr_api_base: str = os.getenv("OCR_API_BASE") or os.getenv("OLLAMA_HOST", "http://host.docker.internal:11434")
    ocr_api_key: str = os.getenv("OCR_API_KEY", "EMPTY")  # vLLM 通常不需要 key，或者设为 EMPTY

    ocr_model: str = os.getenv("OCR_MODEL", "qwen3-vl:8b")
    ocr_prompt: str = os.getenv(
        "OCR_PROMPT",
        "Convert the document to markdown.", # DeepSeek-OCR 推荐的默认提示语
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
