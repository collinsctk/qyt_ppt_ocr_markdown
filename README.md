# PPT OCR to Markdown 服务

作者：乾颐堂（现任明教教主）

## 项目简介
一个面向大批量 PPT/PPTX 的 OCR 服务，按页拆分、持久化进度、可断点恢复。核心特性：
- 上传 PPT/PPTX，自动转换为 PDF 再拆页 PNG，逐页调用 Ollama 模型（默认 `qwen3-vl` 或深度模型）输出 Markdown。
- 状态持久化 SQLite，重启后自动恢复 pending 任务；每页完成即更新汇总 MD/JSON，可随时下载。
- 控制面板：暂停、恢复、停止（标记剩余页失败）、删除（清理 DB 与文件）；SSE 实时日志。
- 保守并发（默认 1），适合 500+ 页长文档，最大化稳定性。

## 目录结构
- `app/`：FastAPI + Celery 代码
  - `main.py`：HTTP API、前端页面、SSE 日志
  - `worker_app.py`：转换与 OCR 任务
  - `models.py`：SQLModel 定义
  - `utils.py`：MD5、日志、提示词管理
  - `templates/index.html`：前端单页
- `Dockerfile`：包含 LibreOffice、poppler、Noto CJK 字体
- `docker-compose.yml`：API + Worker + Redis，引用 `.env`
- `data` 卷：上传/中间/结果/日志/SQLite 数据库存放

## 快速启动
1. 准备 `.env`（已提供示例）：
   ```
   REDIS_URL=redis://redis:6379/0
   OLLAMA_HOST=http://host.docker.internal:11434
   DATA_ROOT=/data
   OCR_MODEL=qwen3-vl:30b
   OCR_TIMEOUT=600
   OCR_MAX_RETRIES=3
   OCR_PROMPT="请识别图片中的所有文字，输出为Markdown格式\n严重注意: 只输出识别到的原始文字, 不要加入任何内容!"
   ```
   - `OLLAMA_HOST` 指向宿主 Ollama 服务；需确保模型已拉取。
   - 可在运行时修改 `/data/config/prompt.txt` 覆盖提示词。
2. 构建并启动：
   ```bash
   docker compose down
   docker compose up -d --build
   ```
3. 访问 `http://localhost:8000`：
   - 拖拽/多选上传 PPT/PPTX。
   - 查看进度、下载 MD、查看实时日志。
   - 使用“暂停/恢复/停止/删除”管理任务。

## 工作流
1. 上传：流式计算 MD5，命中缓存直接复用；否则写入 `/data/uploads/<job>/...`
2. 转换：LibreOffice 转 PDF；pdf2image 拆页 PNG -> `/data/slides/<job>/`
3. 入队：为每页创建 Slide 记录并投递 Celery 队列
4. OCR：调用 Ollama `generate`（温度 0），失败重试 3 次；兜底 `/api/generate`
5. 汇总：每页完成即重写 `/data/results/<job>.md` 和 `<job>.json`

## 常用变量与调优
- `OCR_MODEL`：可换成宿主已拉取的多模态模型（如 `deepseek-ocr`）
- `OCR_TIMEOUT`：长页或慢 GPU 可调大
- `OCR_MAX_RETRIES`：允许的重试次数
- Worker 并发：`docker-compose.yml` 中 Celery `--concurrency`，默认 1 保守

## 任务控制
- 暂停：保持状态不再调度
- 恢复：将 running 切片重置为 pending 并重新入队
- 停止：将未完成页标记失败，终止任务
- 删除：清理 DB 记录与 uploads/pdfs/slides/results/logs 文件

## 日志与故障排查
- 每个任务日志：`/data/logs/<job_id>.log`（前端“日志”按钮 SSE 实时查看）
- 若 OCR 超时/连接失败，日志内会记录原因；自动重试未果会标记失败
- 如无法访问 Ollama：检查宿主 11434 端口、防火墙、`OLLAMA_HOST`

## 版权与署名
作者：乾颐堂，现任明教教主。项目旨在提供稳定、高质量的 PPT OCR 到 Markdown 的一站式方案。***
