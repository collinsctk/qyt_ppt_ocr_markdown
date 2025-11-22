import enum
import datetime
from typing import Optional
from sqlmodel import SQLModel, Field


class JobStatus(str, enum.Enum):
    pending = "pending"
    converting = "converting"
    running = "running"
    paused = "paused"
    stopped = "stopped"
    success = "success"
    partial = "partial"
    failed = "failed"


class SlideStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    success = "success"
    failed = "failed"


class Job(SQLModel, table=True):
    id: str = Field(primary_key=True)
    filename: str
    md5: str
    do_ocr: bool = Field(default=True)
    do_watermark: bool = Field(default=True)
    watermark_text: Optional[str] = Field(default=None)
    created_at: datetime.datetime = Field(default_factory=datetime.datetime.utcnow)
    updated_at: datetime.datetime = Field(default_factory=datetime.datetime.utcnow)
    status: JobStatus = Field(default=JobStatus.pending, index=True)
    watermark_status: str = Field(default="pending")
    total_pages: int = Field(default=0)
    completed_pages: int = Field(default=0)
    failed_pages: int = Field(default=0)
    error: Optional[str] = Field(default=None)
    result_md_path: Optional[str] = Field(default=None)
    result_json_path: Optional[str] = Field(default=None)
    watermark_pdf_path: Optional[str] = Field(default=None)
    watermark_error: Optional[str] = Field(default=None)
    upload_path: Optional[str] = Field(default=None)
    pdf_path: Optional[str] = Field(default=None)


class Slide(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    job_id: str = Field(index=True)
    page_number: int
    image_path: str
    md_text: Optional[str] = Field(default=None)
    status: SlideStatus = Field(default=SlideStatus.pending, index=True)
    error: Optional[str] = Field(default=None)
