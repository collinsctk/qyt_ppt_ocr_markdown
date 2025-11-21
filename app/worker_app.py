import asyncio
import base64
import json
import os
import uuid
from pathlib import Path
from typing import List

import requests
from celery import Celery
from celery.utils.log import get_task_logger
from openai import AsyncOpenAI
from pdf2image import convert_from_path
from sqlmodel import select

from config import settings
from db import Session, engine
from models import Job, JobStatus, Slide, SlideStatus
from utils import append_log, get_prompt_text, run_command

celery = Celery(
    "ppt_ocr",
    broker=settings.redis_url,
    backend=settings.redis_url,
)

celery.conf.update(
    task_track_started=True,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    broker_transport_options={"visibility_timeout": 60 * 60 * 6},  # 6h
)

logger = get_task_logger(__name__)
async_client = AsyncOpenAI(
    base_url=settings.ollama_api_base,
    api_key=os.getenv("OLLAMA_API_KEY", "ollama"),
)


def _update_job_stats(session: Session, job: Job) -> None:
    total = (
        session.exec(select(Slide).where(Slide.job_id == job.id)).all()
    )
    completed = [s for s in total if s.status == SlideStatus.success]
    failed = [s for s in total if s.status == SlideStatus.failed]

    job.total_pages = len(total)
    job.completed_pages = len(completed)
    job.failed_pages = len(failed)

    # 保持手动状态（paused/stopped），否则按进度推导
    if job.status not in {JobStatus.paused, JobStatus.stopped}:
        if job.failed_pages == 0 and job.completed_pages == job.total_pages and job.total_pages > 0:
            job.status = JobStatus.success
        elif job.completed_pages > 0 and (job.failed_pages > 0):
            job.status = JobStatus.partial
        elif job.failed_pages == job.total_pages and job.total_pages > 0:
            job.status = JobStatus.failed
        else:
            job.status = JobStatus.running


def _assemble_md(job: Job, session: Session) -> None:
    slides = session.exec(
        select(Slide).where(Slide.job_id == job.id).order_by(Slide.page_number)
    ).all()
    lines = [f"# OCR Result for {job.filename}", f"- 文件MD5: `{job.md5}`", f"- 总页数: {job.total_pages}", ""]

    payload = {
        "job_id": job.id,
        "filename": job.filename,
        "md5": job.md5,
        "total_pages": job.total_pages,
        "slides": [],
    }

    for slide in slides:
        lines.append(f"## Slide {slide.page_number}")
        if slide.md_text:
            lines.append(slide.md_text.strip())
        else:
            lines.append("*(未识别内容)*")
        lines.append("")
        payload["slides"].append(
            {
                "page": slide.page_number,
                "status": slide.status.value,
                "text": slide.md_text,
                "error": slide.error,
            }
        )

    result_dir = Path(settings.data_root / "results")
    result_md = result_dir / f"{job.id}.md"
    result_json = result_dir / f"{job.id}.json"

    result_md.write_text("\n".join(lines), encoding="utf-8")
    result_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    job.result_md_path = str(result_md)
    job.result_json_path = str(result_json)


@celery.task(bind=True, max_retries=1, default_retry_delay=10)
def convert_ppt(self, job_id: str):
    with Session(engine) as session:
        job = session.get(Job, job_id)
        if not job:
            logger.error("Job %s not found", job_id)
            return
        try:
            if job.status in {JobStatus.paused, JobStatus.stopped}:
                append_log(job.id, f"任务状态为 {job.status.value}，跳过转换", settings.data_root)
                return
            job.status = JobStatus.converting
            session.add(job)
            session.commit()
            session.refresh(job)
            if not job.upload_path:
                raise RuntimeError("缺少上传文件路径")
            upload_path = Path(job.upload_path)
            if not upload_path.exists():
                raise RuntimeError(f"上传文件不存在: {upload_path}")

            append_log(job.id, f"开始转换 PPT 为 PDF: {upload_path.name}", settings.data_root)

            pdf_dir = Path(settings.data_root / "pdfs" / job.id)
            slides_dir = Path(settings.data_root / "slides" / job.id)
            pdf_dir.mkdir(parents=True, exist_ok=True)
            slides_dir.mkdir(parents=True, exist_ok=True)

            # PPT/PPTX -> PDF
            pdf_path = pdf_dir / f"{upload_path.stem}.pdf"
            code, out, err = run_command(
                [
                    "soffice",
                    "--headless",
                    "--nologo",
                    "--nodefault",
                    "--nolockcheck",
                    "--norestore",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(pdf_dir),
                    str(upload_path),
                ],
                timeout=30 * 60,
            )
            if code != 0 or not pdf_path.exists():
                append_log(job.id, f"soffice 转换失败: {err or out}", settings.data_root)
                job.status = JobStatus.failed
                job.error = f"转换PDF失败: {err or out}"
                session.add(job)
                session.commit()
                return

            job.pdf_path = str(pdf_path)
            session.add(job)
            session.commit()

            # PDF -> PNG (逐页路径)
            images: List[Path] = convert_from_path(
                str(pdf_path),
                dpi=200,
                fmt="png",
                output_folder=str(slides_dir),
                output_file="slide",
                paths_only=True,
                thread_count=2,
            )
            images = sorted([Path(p) for p in images], key=lambda p: p.name)
            if not images:
                append_log(job.id, "PDF 转 PNG 得到 0 页", settings.data_root)
                job.status = JobStatus.failed
                job.error = "PDF 转 PNG 得到 0 页"
                session.add(job)
                session.commit()
                return
            append_log(job.id, f"PDF 转 PNG 完成，生成 {len(images)} 张", settings.data_root)

            # 新建 Slide 记录并派发 OCR
            for idx, image in enumerate(images, start=1):
                slide = Slide(
                    job_id=job.id,
                    page_number=idx,
                    image_path=str(image),
                    status=SlideStatus.pending,
                )
                session.add(slide)
            session.commit()

            job.status = JobStatus.running
            session.add(job)
            session.commit()
            append_log(job.id, f"转换完成，共 {len(images)} 页，开始入队 OCR", settings.data_root)

            for slide in session.exec(
                select(Slide).where(Slide.job_id == job.id, Slide.status == SlideStatus.pending)
            ):
                ocr_slide.delay(slide.id)

        except Exception as exc:  # noqa: BLE001
            logger.exception("convert_ppt failed for job %s", job_id)
            try:
                job.status = JobStatus.failed
                job.error = str(exc)
                session.add(job)
                session.commit()
                append_log(job.id, f"转换阶段异常: {exc}", settings.data_root)
            finally:
                raise self.retry(exc=exc)


@celery.task(bind=True, max_retries=3, default_retry_delay=60)
def ocr_slide(self, slide_id: int):
    with Session(engine) as session:
        slide = session.get(Slide, slide_id)
        if not slide:
            logger.error("Slide %s not found", slide_id)
            return
        job = session.get(Job, slide.job_id)
        if not job:
            logger.error("Job missing for slide %s", slide_id)
            return

        # 若任务被暂停/停止，直接返回等待后续操作
        if job.status == JobStatus.paused:
            append_log(job.id, f"OCR 暂停中，跳过页 {slide.page_number}", settings.data_root)
            return
        if job.status == JobStatus.stopped:
            slide.status = SlideStatus.failed
            slide.error = "任务已停止"
            session.add(slide)
            session.commit()
            append_log(job.id, f"OCR 终止: 第 {slide.page_number} 页", settings.data_root)
            _update_job_stats(session, job)
            _assemble_md(job, session)
            session.add(job)
            session.commit()
            return

        slide.status = SlideStatus.running
        session.add(slide)
        session.commit()

        prompt = get_prompt_text(settings.data_root, settings.ocr_prompt)
        append_log(job.id, f"OCR 开始: 第 {slide.page_number} 页", settings.data_root)
        with open(slide.image_path, "rb") as fp:
            img_b64 = base64.b64encode(fp.read()).decode("ascii")

        try:
            async def _call():
                return await async_client.chat.completions.create(
                    model=settings.ocr_model,
                    messages=[
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": prompt},
                                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                            ],
                        }
                    ],
                    max_tokens=1600,
                    temperature=0,
                    stream=False,
                    timeout=settings.ocr_timeout + 120,
                )

            resp = asyncio.run(_call())
            msg = resp.choices[0].message
            content = (msg.content or "") or (getattr(msg, "reasoning", None) or "")
            def _looks_like_md(txt: str) -> bool:
                """粗略判断是否像 Markdown，避免模型返回长篇“思考过程”."""
                t = txt.lstrip()
                starts = ("#", "-", "*", "<", "1.", "2.", "3.", "|")
                if any(t.startswith(s) for s in starts):
                    return True
                markers = ["\n- ", "\n* ", "\n#", "<table", "</table>", "|"]
                return any(m in txt for m in markers)
            # 若内容为空或异常，兜底用 /api/generate
            prompt_phrase = "请识别图片中的所有文字"
            bad_content = (
                not content.strip()
                or not _looks_like_md(content)
                or content.count(prompt_phrase) > 2
                or len(content.strip()) < 12
            )
            if bad_content:
                fb_payload = {
                    "model": settings.ocr_model,
                    "prompt": prompt,
                    "images": [img_b64],
                    "stream": False,
                    "options": {"num_predict": 4096, "temperature": 0},
                }
                fb_resp = requests.post(
                    f"{settings.ollama_host}/api/generate",
                    json=fb_payload,
                    timeout=(10, settings.ocr_timeout + 120),
                )
                if fb_resp.status_code != 200:
                    raise RuntimeError(f"Ollama generate 兜底失败: {fb_resp.status_code} {fb_resp.text}")
                fb_data = fb_resp.json()
                content = (fb_data.get("response") or fb_data.get("thinking") or "").strip()
            if not content.strip():
                raise RuntimeError("Ollama 返回空内容(含兜底)")
            # 简单清洗：去除提示语复读、合并连续重复行
            def _clean_md(txt: str) -> str:
                lines = []
                last = None
                for line in txt.splitlines():
                    if prompt_phrase in line:
                        continue
                    if line.strip() == last:
                        continue
                    lines.append(line)
                    last = line.strip()
                return "\n".join(lines).strip()

            slide.md_text = _clean_md(content)
            slide.status = SlideStatus.success
            slide.error = None
        except Exception as exc:  # noqa: BLE001
            logger.exception("OCR failed slide %s", slide_id)
            append_log(job.id, f"OCR 失败: 第 {slide.page_number} 页, 原因: {exc}", settings.data_root)
            # 未达到重试上限，保持 pending 以便重试
            if self.request.retries < self.max_retries:
                slide.status = SlideStatus.pending
                slide.error = str(exc)
                session.add(slide)
                session.commit()
                raise self.retry(exc=exc)
            slide.status = SlideStatus.failed
            slide.error = str(exc)
            session.add(slide)
            session.commit()
        else:
            session.add(slide)
            session.commit()
            append_log(job.id, f"OCR 完成: 第 {slide.page_number} 页", settings.data_root)

        # 汇总更新
        job = session.get(Job, slide.job_id)
        _update_job_stats(session, job)
        _assemble_md(job, session)
        append_log(job.id, f"汇总更新，状态: {job.status.value}", settings.data_root)
        session.add(job)
        session.commit()


def reset_stale_to_pending() -> None:
    """在启动时重置运行中的任务到待处理，并为已有的切片重新入队 OCR。"""
    with Session(engine) as session:
        dirty = False
        for slide in session.exec(select(Slide).where(Slide.status == SlideStatus.running)):
            slide.status = SlideStatus.pending
            dirty = True
            session.add(slide)
        for job in session.exec(select(Job).where(Job.status.in_([JobStatus.running, JobStatus.converting]))):
            job.status = JobStatus.pending
            job.error = "检测到重启，重置为待处理"
            dirty = True
            session.add(job)
        if dirty:
            session.commit()

        # 对已有切片但处于待处理的任务重入队（如重启后）
        jobs = session.exec(select(Job)).all()
        for job in jobs:
            if job.status in {JobStatus.paused, JobStatus.stopped}:
                continue
            pending_slides = session.exec(
                select(Slide).where(Slide.job_id == job.id, Slide.status == SlideStatus.pending)
            ).all()
            if not pending_slides:
                continue
            if job.pdf_path:
                job.status = JobStatus.running
                session.add(job)
                session.commit()
                append_log(job.id, f"重启后重新入队 OCR，剩余 {len(pending_slides)} 页", settings.data_root)
                for slide in pending_slides:
                    ocr_slide.delay(slide.id)


def enqueue_pending(job_id: str) -> int:
    """将 job 的 pending 切片重新入队，返回数量。"""
    with Session(engine) as session:
        job = session.get(Job, job_id)
        if not job:
            return 0
        pending_slides = session.exec(
            select(Slide).where(Slide.job_id == job.id, Slide.status == SlideStatus.pending)
        ).all()
        for slide in pending_slides:
            ocr_slide.delay(slide.id)
        if pending_slides:
            append_log(job.id, f"重新入队 OCR：{len(pending_slides)} 页", settings.data_root)
        return len(pending_slides)
