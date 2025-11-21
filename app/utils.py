import hashlib
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Iterable, List, Tuple


def stream_md5(file_obj, chunk_size: int = 1024 * 1024) -> str:
    """流式计算 MD5，适合大文件。"""
    md5 = hashlib.md5()
    while True:
        chunk = file_obj.read(chunk_size)
        if not chunk:
            break
        md5.update(chunk)
    return md5.hexdigest()


def run_command(cmd: List[str], timeout: int = 600) -> Tuple[int, str, str]:
    """执行外部命令，返回 (code, stdout, stderr)。"""
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )
    return proc.returncode, proc.stdout, proc.stderr


def append_log(job_id: str, message: str, base_dir: Path) -> None:
    """为某个任务追加日志行，附带时间戳。"""
    ts = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    log_dir = Path(base_dir) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / f"{job_id}.log").open("a", encoding="utf-8") as f:
        f.write(f"[{ts}] {message}\n")
