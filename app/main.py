import asyncio
import shutil
import uuid
from pathlib import Path
from typing import List

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import StreamingResponse
from sqlmodel import Session, select

from config import settings
from db import get_session, init_db, ensure_job_columns
from font_bootstrap import ensure_fonts
from models import Job, JobStatus, Slide, SlideStatus
from utils import append_log, get_prompt_text, set_prompt_text, stream_md5
from worker_app import (
    _assemble_md,
    _update_job_stats,
    convert_ppt,
    enqueue_pending,
    reset_stale_to_pending,
    watermark_job,
)

app = FastAPI(title="PPT OCR to Markdown", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")


def _compute_wm_status(job: Job, session: Session | None = None) -> str:
    """确保水印状态与文件实际存在保持一致，并在需要时回写。"""
    if not job.do_watermark:
        return "off"

    # 优先检查已记录路径
    if job.watermark_pdf_path and Path(job.watermark_pdf_path).exists():
        if job.watermark_status != "success":
            job.watermark_status = "success"
            if session:
                session.add(job)
                session.commit()
        return "success"

    # 尝试按约定文件名匹配
    candidate = Path(settings.data_root) / "results" / f"{job.id}_watermarked.pdf"
    if candidate.exists():
        job.watermark_pdf_path = str(candidate)
        job.watermark_status = "success"
        if session:
            session.add(job)
            session.commit()
        return "success"

    # 如果有错误记录则返回 failed
    if job.watermark_status == "failed":
        return "failed"

    return job.watermark_status or "pending"


@app.on_event("startup")
def on_startup():
    ensure_fonts()
    init_db()
    ensure_job_columns()
    reset_stale_to_pending()


@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    # 预置配置到模板，前端可直接读取，避免网络/缓存问题
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "initial_model": settings.ocr_model,
            "initial_prompt": get_prompt_text(settings.data_root, settings.ocr_prompt),
            "initial_watermark": settings.watermark_text,
        },
    )


@app.get("/api/jobs")
def list_jobs(session: Session = Depends(get_session)):
    jobs = session.exec(
        select(Job).order_by(Job.created_at.desc()).limit(50)
    ).all()
    payload = []
    for job in jobs:
        wm_status = _compute_wm_status(job, session=session)
        payload.append(
            {
                "id": job.id,
                "filename": job.filename,
                "md5": job.md5,
                "status": job.status.value,
                "watermark_status": wm_status,
                "do_ocr": job.do_ocr,
                "do_watermark": job.do_watermark,
                "total_pages": job.total_pages,
                "completed_pages": job.completed_pages,
                "failed_pages": job.failed_pages,
                "created_at": job.created_at.isoformat(),
            }
        )
    return {"items": payload}


@app.get("/api/status/{job_id}")
def job_status(job_id: str, session: Session = Depends(get_session)):
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    wm_status = _compute_wm_status(job, session=session)
    return {
        "id": job.id,
        "filename": job.filename,
        "md5": job.md5,
        "status": job.status.value,
        "watermark_status": wm_status,
        "do_ocr": job.do_ocr,
        "do_watermark": job.do_watermark,
        "total_pages": job.total_pages,
        "completed_pages": job.completed_pages,
        "failed_pages": job.failed_pages,
        "error": job.error,
        "result_md": job.result_md_path,
        "result_json": job.result_json_path,
        "watermark_pdf": job.watermark_pdf_path,
        "watermark_error": job.watermark_error,
    }


@app.get("/api/result/{job_id}")
def job_result(job_id: str, session: Session = Depends(get_session)):
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    wm_status = _compute_wm_status(job, session=session)
    slides = session.exec(select(Slide).where(Slide.job_id == job_id).order_by(Slide.page_number)).all()
    return {
        "job": {
            "id": job.id,
            "filename": job.filename,
            "md5": job.md5,
            "status": job.status.value,
            "watermark_status": wm_status,
            "do_ocr": job.do_ocr,
            "do_watermark": job.do_watermark,
            "total_pages": job.total_pages,
            "completed_pages": job.completed_pages,
            "failed_pages": job.failed_pages,
            "error": job.error,
            "watermark_pdf": job.watermark_pdf_path,
            "watermark_error": job.watermark_error,
        },
        "slides": [
            {
                "page": s.page_number,
                "status": s.status.value,
                "text": s.md_text,
                "error": s.error,
            }
            for s in slides
        ],
    }


@app.post("/api/job/{job_id}/pause")
def pause_job(job_id: str, session: Session = Depends(get_session)):
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    job.status = JobStatus.paused
    session.add(job)
    session.commit()
    append_log(job.id, "任务已暂停", settings.data_root)
    return {"ok": True}


@app.post("/api/job/{job_id}/resume")
def resume_job(job_id: str, session: Session = Depends(get_session)):
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    # 将运行中的切片重置为待处理，防止卡死
    running_slides = session.exec(
        select(Slide).where(Slide.job_id == job.id, Slide.status == SlideStatus.running)
    ).all()
    for s in running_slides:
        s.status = SlideStatus.pending
        s.error = "resume reset from running"
        session.add(s)
    job.status = JobStatus.running
    job.error = None
    session.add(job)
    session.commit()
    count = enqueue_pending(job.id)
    append_log(job.id, f"任务恢复，重新入队 {count} 页", settings.data_root)
    return {"ok": True, "enqueued": count}


@app.post("/api/job/{job_id}/stop")
def stop_job(job_id: str, session: Session = Depends(get_session)):
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    slides = session.exec(
        select(Slide).where(Slide.job_id == job.id, Slide.status.in_([SlideStatus.pending, SlideStatus.running]))
    ).all()
    for s in slides:
        s.status = SlideStatus.failed
        s.error = "任务已停止"
        session.add(s)
    job.status = JobStatus.stopped
    session.add(job)
    session.commit()
    _update_job_stats(session, job)
    _assemble_md(job, session)
    session.add(job)
    session.commit()
    append_log(job.id, f"任务已停止，未完成页标记失败 {len(slides)}", settings.data_root)
    return {"ok": True, "failed": len(slides)}


@app.delete("/api/job/{job_id}")
def delete_job(job_id: str, session: Session = Depends(get_session)):
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")

    # 删除文件
    paths = [
        Path(settings.data_root) / "uploads" / job.id,
        Path(settings.data_root) / "pdfs" / job.id,
        Path(settings.data_root) / "slides" / job.id,
        Path(job.result_md_path) if job.result_md_path else None,
        Path(job.result_json_path) if job.result_json_path else None,
        Path(settings.data_root) / "logs" / f"{job.id}.log",
    ]
    for path in paths:
        if path and path.exists():
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass

    slides = session.exec(select(Slide).where(Slide.job_id == job.id)).all()
    for s in slides:
        session.delete(s)
    session.delete(job)
    session.commit()
    return {"ok": True}


@app.get("/api/result/{job_id}/md")
def download_md(job_id: str, session: Session = Depends(get_session)):
    job = session.get(Job, job_id)
    if not job or not job.result_md_path:
        raise HTTPException(status_code=404, detail="result not found")
    return FileResponse(
        path=job.result_md_path,
        media_type="text/markdown",
        filename=f"{Path(job.result_md_path).name}",
    )


class WatermarkReq(BaseModel):
    text: str | None = None


@app.post("/api/job/{job_id}/watermark")
def generate_watermark_pdf(job_id: str, body: WatermarkReq, session: Session = Depends(get_session)):
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    job.watermark_status = "running"
    session.add(job)
    session.commit()
    watermark_job.delay(job.id, body.text)
    append_log(job.id, f"收到水印生成请求: {body.text or settings.watermark_text}", settings.data_root)
    return {"ok": True, "watermark_pdf": job.watermark_pdf_path}


@app.get("/api/result/{job_id}/watermark")
def download_watermark_pdf(job_id: str, session: Session = Depends(get_session)):
    job = session.get(Job, job_id)
    if not job or not job.watermark_pdf_path:
        raise HTTPException(status_code=404, detail="watermark pdf not found")
    return FileResponse(
        path=job.watermark_pdf_path,
        media_type="application/pdf",
        filename=f"{Path(job.watermark_pdf_path).name}",
    )


class StartReq(BaseModel):
    watermark_text: str | None = None


@app.post("/api/job/{job_id}/start")
def start_job(job_id: str, body: StartReq, session: Session = Depends(get_session)):
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    if job.total_pages > 0 or job.status in {JobStatus.converting, JobStatus.running}:
        return {"ok": True, "message": "job already started"}

    # 水印文本校验
    wm_text = body.watermark_text or job.watermark_text or settings.watermark_text
    if job.do_watermark and (not wm_text or not wm_text.strip()):
        raise HTTPException(status_code=400, detail="水印文本不能为空")
    job.watermark_text = wm_text
    session.add(job)
    session.commit()

    convert_ppt.delay(job.id)
    append_log(job.id, f"用户触发开始，水印文本: {wm_text if job.do_watermark else '未启用水印'}", settings.data_root)
    return {"ok": True}


class OptionUpdate(BaseModel):
    do_ocr: bool
    do_watermark: bool
    watermark_text: str | None = None


@app.post("/api/job/{job_id}/options")
def update_options(job_id: str, body: OptionUpdate, session: Session = Depends(get_session)):
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    # 仅允许未开始的任务修改选项
    if job.total_pages > 0 or job.status not in {JobStatus.pending, JobStatus.failed, JobStatus.partial, JobStatus.success} and job.status != JobStatus.pending:
        raise HTTPException(status_code=400, detail="job already started")
    job.do_ocr = body.do_ocr
    job.do_watermark = body.do_watermark
    job.watermark_text = body.watermark_text or job.watermark_text
    session.add(job)
    session.commit()
    append_log(job.id, f"更新任务选项: OCR={job.do_ocr}, 水印={job.do_watermark}, 文本={job.watermark_text}", settings.data_root)
    return {"ok": True, "do_ocr": job.do_ocr, "do_watermark": job.do_watermark, "watermark_text": job.watermark_text}


@app.post("/api/upload")
async def upload(
    files: List[UploadFile] = File(...),
    do_ocr: bool = Form(True),
    do_watermark: bool = Form(True),
    watermark_text: str | None = Form(None),
    session: Session = Depends(get_session),
):
    if not files:
        raise HTTPException(status_code=400, detail="no files provided")

    jobs_created = []
    for upload_file in files:
        suffix = Path(upload_file.filename).suffix.lower()
        if suffix not in {".ppt", ".pptx"}:
            raise HTTPException(status_code=400, detail=f"不支持的文件类型: {upload_file.filename}")

        # 流式写入并计算 MD5
        job_id = uuid.uuid4().hex
        upload_dir = Path(settings.data_root / "uploads" / job_id)
        upload_dir.mkdir(parents=True, exist_ok=True)
        target_path = upload_dir / upload_file.filename

        md5 = stream_md5(upload_file.file)
        upload_file.file.seek(0)

        # 查重
        existing = session.exec(select(Job).where(Job.md5 == md5, Job.status.in_([JobStatus.success, JobStatus.partial]))).first()
        if existing:
            jobs_created.append({"job_id": existing.id, "filename": existing.filename, "md5": existing.md5, "status": existing.status.value, "cached": True})
            continue

        with target_path.open("wb") as f:
            while True:
                chunk = await upload_file.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)

        job = Job(
            id=job_id,
            filename=upload_file.filename,
            md5=md5,
            do_ocr=do_ocr,
            do_watermark=do_watermark,
            watermark_text=watermark_text,
            status=JobStatus.pending,
            upload_path=str(target_path),
        )
        session.add(job)
        session.commit()
        append_log(job.id, f"接收文件完成，大小约 {target_path.stat().st_size} 字节，待开始", settings.data_root)
        jobs_created.append({"job_id": job.id, "filename": job.filename, "md5": job.md5, "status": job.status.value, "cached": False})

    return {"jobs": jobs_created}


@app.get("/healthz")
def health():
    return {"ok": True}


class PromptUpdate(BaseModel):
    prompt: str


@app.get("/api/config")
def get_config():
    return {
        "model": settings.ocr_model,
        "prompt": get_prompt_text(settings.data_root, settings.ocr_prompt),
        "watermark_text_default": settings.watermark_text,
    }


@app.post("/api/prompt")
def update_prompt(body: PromptUpdate):
    text = body.prompt.strip()
    if not text:
        raise HTTPException(status_code=400, detail="prompt 不能为空")
    set_prompt_text(settings.data_root, text)
    return {"ok": True, "prompt": text}


@app.get("/api/logs/{job_id}")
async def stream_logs(job_id: str):
    log_path = Path(settings.data_root) / "logs" / f"{job_id}.log"
    if not log_path.exists():
        # 若日志尚未创建，提前建空文件，SSE 等待后续内容
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.touch()

    async def event_stream():
        heartbeat = 0
        with log_path.open("r", encoding="utf-8") as f:
            f.seek(0, 0)
            while True:
                line = f.readline()
                if line:
                    yield f"data: {line.rstrip()}\n\n"
                    heartbeat = 0
                else:
                    await asyncio.sleep(1)
                    heartbeat += 1
                    if heartbeat % 10 == 0:
                        yield ": keepalive\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")
