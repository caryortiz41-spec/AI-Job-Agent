"""Cross-process serialization of this project's Ollama calls; no employer actions."""
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
import fcntl

ROOT=Path(__file__).resolve().parent.parent

class ModelWorkloadBusy(ValueError):
    pass

@contextmanager
def exclusive_lock(name):
    path=ROOT/'data'/name;path.parent.mkdir(exist_ok=True)
    with path.open('a') as handle:
        try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            yield False;return
        try:yield True
        finally:fcntl.flock(handle,fcntl.LOCK_UN)


def serialized_model(function):
    @wraps(function)
    def call(*args,**kwargs):
        with exclusive_lock('ollama_workload.lock') as acquired:
            if not acquired:raise ModelWorkloadBusy('Another local model task is running; retry later')
            return function(*args,**kwargs)
    return call
