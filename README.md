# 乾颐堂 PPT 综合处理系统（PPT OCR + 高清水印 PDF）

作者：乾颐堂（现任明教教主）

## 项目简介
一个面向大批量 PPT/PPTX 的综合处理服务，专为 **DeepSeek-OCR (vLLM)** 优化，支持 **双通道并行**：
- 上传 PPT/PPTX → 自动转 PDF → 拆页 PNG（默认 300 DPI，可调） → 两条链路并行：
  - **OCR**：调用本地 vLLM DeepSeek-OCR 模型输出 Markdown。
  - **水印 PDF**：对切片批量叠加高清交错水印，图片合成 PDF，不可复制文字，默认水印文案“乾颐堂 · 现任明教教主”（可通过 `.env`/前端修改）。
- 支持长文档（500+页），断点续传、失败重试、实时日志、状态芯片/双进度条可视化。

## 目录结构
- `app/`：FastAPI + Celery 核心代码
  - `main.py`：API、前端模板、SSE 日志
  - `worker_app.py`：转换、OCR、水印任务
  - `models.py` / `db.py`：SQLModel + SQLite
  - `utils.py`：MD5、日志、提示词、水印绘制
  - `templates/index.html`：前端单页
- `Dockerfile`：集成 LibreOffice、Poppler 等转换工具
- `docker-compose.yml`：服务编排（API + Worker + Redis）
- `.env`：环境配置（指定 vLLM 地址）
- `data`：uploads/pdfs/slides/results/logs/app.db；`fonts/`：自带字体挂载点（保持 PPT 原字体/水印字体）

## 部署指南

### 前置条件
1.  **NVIDIA GPU**：显存需覆盖模型需求（建议 24GB+，如 4090）。
2.  **Docker & Docker Compose**：已安装。
3.  **vLLM 环境**：宿主机需预先下载好 DeepSeek-OCR 模型权重。

### 第一步：启动 vLLM 服务 (宿主机)
建议在宿主机直接运行 vLLM 以获得最佳性能和硬件兼容性。请确保已安装 `vllm` 库。

```bash
# 假设模型路径位于 /data/huggingface/models/DeepSeek/DeepSeek-OCR
vllm serve /data/huggingface/models/DeepSeek/DeepSeek-OCR \
  --served-model-name deepseek_ocr \
  --host 0.0.0.0 \
  --port 9090 \
  --logits-processors vllm.model_executor.models.deepseek_ocr:NGramPerReqLogitsProcessor \
  --no-enable-prefix-caching \
  --mm-processor-cache-gb 0 \
  --trust-remote-code \
  --dtype bfloat16 \
  --max-model-len 8192
```

*等待 vLLM 启动完毕，显示 `Uvicorn running on http://0.0.0.0:9090` 后再进行下一步。*

### 第二步：配置环境变量
创建或修改 `.env` 文件，指向宿主机的 vLLM 服务：

```ini
REDIS_URL=redis://redis:6379/0
DATA_ROOT=/data

# OCR 后端配置 (适配 vLLM)
# host.docker.internal 用于容器访问宿主机端口
OCR_API_BASE=http://host.docker.internal:9090/v1
OCR_API_KEY=EMPTY
OCR_MODEL=deepseek_ocr
OCR_PROMPT="<|grounding|>Convert the document to markdown."

# 任务参数
OCR_TIMEOUT=600
OCR_MAX_RETRIES=3

# 水印参数（默认文案，可改）
WATERMARK_TEXT="乾颐堂 · 现任明教教主"
# 可选：WATERMARK_FONT=msyh.ttf
# 可选：WATERMARK_OPACITY=120 WATERMARK_SPACING=140 WATERMARK_ANGLE=35 IMAGE_DPI=300
```

### 第三步：启动应用服务
```bash
# 构建并后台启动
docker compose down
docker compose up -d --build
```

访问 `http://localhost:8000` 即可开始使用。

## 功能特性
*   **双通道并行**：同一 PPT 同时生成 Markdown 与高清水印 PDF，任一完成即可下载，互不等待。
*   **DeepSeek-OCR 深度适配**：支持 NGram 去重参数、Base64 图片编码，精准识别幻灯片内容。
*   **高保真水印**：PNG 叠加交错水印，图片 PDF 无法复制文字；支持自定义水印文案/字体（挂载 `fonts/`）。
*   **智能显存保护**：Worker 可对超大图片压缩，防止 vLLM 显存溢出 (可调 DPI)。
*   **断点恢复**：任务中断或服务重启后可继续处理未完成页面。
*   **实时日志与可视化**：前端彩色芯片、双进度条分离显示 OCR/水印状态，SSE 推送日志。

## 常见问题
1.  **vLLM 启动失败**：检查 CUDA 驱动版本是否满足 vLLM 要求，或尝试降级 vLLM 版本。
2.  **Worker 报错 Connection Refused**：确认 `.env` 中的 `OCR_API_BASE` 是否正确，以及宿主机防火墙是否放行 9090 端口。
3.  **OOM (Out of Memory)**：
    *   检查是否开启了图片压缩（代码已默认开启）。
    *   尝试降低 vLLM 的 `gpu_memory_utilization` 或减少 Celery 并发数。
4.  **水印状态不更新**：系统会检查 `_watermarked.pdf` 存在即回写 success，如仍异常请查看 `/data/logs/<job>.log`。
5.  **字体不一致**：将 PPT 使用的字体放到 `fonts/`（挂载 `/data/fonts`），必要时设置 `WATERMARK_FONT`，重启后生效。

## 许可证
MIT License

Copyright (c) 2025 乾颐堂

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
