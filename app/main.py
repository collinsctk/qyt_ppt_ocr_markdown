import asyncio
import uuid
from pathlib import Path
from typing import List

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.requests import Request
from starlette.responses import StreamingResponse
from sqlmodel import Session, select

from config import settings
from db import get_session, init_db
from models import Job, JobStatus, Slide, SlideStatus
from utils import append_log, stream_md5
from worker_app import convert_ppt, reset_stale_to_pending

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


@app.on_event("startup")
def on_startup():
    init_db()
    reset_stale_to_pending()


@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/api/jobs")
def list_jobs(session: Session = Depends(get_session)):
    jobs = session.exec(
        select(Job).order_by(Job.created_at.desc()).limit(50)
    ).all()
    payload = []
    for job in jobs:
        payload.append(
            {
                "id": job.id,
                "filename": job.filename,
                "md5": job.md5,
                "status": job.status.value,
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
    return {
        "id": job.id,
        "filename": job.filename,
        "md5": job.md5,
        "status": job.status.value,
        "total_pages": job.total_pages,
        "completed_pages": job.completed_pages,
        "failed_pages": job.failed_pages,
        "error": job.error,
        "result_md": job.result_md_path,
        "result_json": job.result_json_path,
    }


@app.get("/api/result/{job_id}")
def job_result(job_id: str, session: Session = Depends(get_session)):
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    slides = session.exec(select(Slide).where(Slide.job_id == job_id).order_by(Slide.page_number)).all()
    return {
        "job": {
            "id": job.id,
            "filename": job.filename,
            "md5": job.md5,
            "status": job.status.value,
            "total_pages": job.total_pages,
            "completed_pages": job.completed_pages,
            "failed_pages": job.failed_pages,
            "error": job.error,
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


@app.post("/api/upload")
async def upload(files: List[UploadFile] = File(...), session: Session = Depends(get_session)):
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
            status=JobStatus.pending,
            upload_path=str(target_path),
        )
        session.add(job)
        session.commit()
        append_log(job.id, f"接收文件完成，大小约 {target_path.stat().st_size} 字节，开始转换", settings.data_root)
        jobs_created.append({"job_id": job.id, "filename": job.filename, "md5": job.md5, "status": job.status.value, "cached": False})

        convert_ppt.delay(job.id)

    return {"jobs": jobs_created}


@app.get("/healthz")
def health():
    return {"ok": True}


@app.get("/api/logs/{job_id}")
async def stream_logs(job_id: str):
    log_path = Path(settings.data_root) / "logs" / f"{job_id}.log"
    if not log_path.exists():
        raise HTTPException(status_code=404, detail="log not found")

    async def event_stream():
        with log_path.open("r", encoding="utf-8") as f:
            f.seek(0, 0)
            while True:
                line = f.readline()
                if line:
                    yield f"data: {line.rstrip()}\n\n"
                else:
                    await asyncio.sleep(1)

    return StreamingResponse(event_stream(), media_type="text/event-stream")
