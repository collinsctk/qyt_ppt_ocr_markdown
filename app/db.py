from pathlib import Path
from sqlmodel import SQLModel, create_engine, Session

from config import settings

DB_PATH = Path(settings.data_root / "app.db")
engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})


def init_db() -> None:
    SQLModel.metadata.create_all(engine)


def get_session():
    with Session(engine) as session:
        yield session


def ensure_job_columns() -> None:
    """保证新增列存在（简单 ALTER，适用于 SQLite 轻量升级）。"""
    with engine.connect() as conn:
        cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(job)").fetchall()}
        alters = []
        if "do_ocr" not in cols:
            alters.append("ALTER TABLE job ADD COLUMN do_ocr BOOLEAN DEFAULT 1")
        if "do_watermark" not in cols:
            alters.append("ALTER TABLE job ADD COLUMN do_watermark BOOLEAN DEFAULT 1")
        if "watermark_status" not in cols:
            alters.append("ALTER TABLE job ADD COLUMN watermark_status VARCHAR DEFAULT 'pending'")
        if "watermark_pdf_path" not in cols:
            alters.append("ALTER TABLE job ADD COLUMN watermark_pdf_path VARCHAR")
        if "watermark_error" not in cols:
            alters.append("ALTER TABLE job ADD COLUMN watermark_error VARCHAR")
        if "watermark_text" not in cols:
            alters.append("ALTER TABLE job ADD COLUMN watermark_text VARCHAR")
        for sql in alters:
            conn.exec_driver_sql(sql)
