"""Cross-process locking for resume generation on Linux."""

import fcntl
from contextlib import contextmanager
from pathlib import Path

LOCK_DIR = Path(__file__).resolve().parent.parent / "data" / "resume_locks"


@contextmanager
def resume_generation_lock(job_id):
    """Yield True if the job-specific lock was acquired."""
    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = LOCK_DIR / f"job_{int(job_id)}.lock"

    with lock_path.open("a+") as lock_file:
        try:
            fcntl.flock(
                lock_file.fileno(),
                fcntl.LOCK_EX | fcntl.LOCK_NB,
            )
        except BlockingIOError:
            yield False
            return

        try:
            yield True
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
