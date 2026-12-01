"""Local scheduled-work receipts, serialization and bounded read-only retries.

No employer submission, document delivery, or systemd activation is performed here.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import fcntl
import json
import os
import signal
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
TEMPORARY = 75
MAX_RUNS_PER_DAY = 3


def transient(exc):
    import requests
    from app.workload_lock import ModelWorkloadBusy
    if isinstance(exc, requests.exceptions.SSLError):
        return False
    if isinstance(exc, (requests.Timeout, requests.ConnectionError, ModelWorkloadBusy)):
        return True
    return isinstance(exc, requests.HTTPError) and exc.response is not None and exc.response.status_code in {408, 429, 500, 502, 503, 504}


def retry_get(url, **kwargs):
    """Retry only retrieval, never employer POST/upload/submission or invalid content."""
    import requests
    for attempt in range(3):
        try:
            response = requests.get(url, **kwargs)
            response.raise_for_status()
            return response
        except requests.RequestException as exc:
            if not transient(exc) or attempt == 2:
                raise
            # Deliberately bounded; the workflow also has an outer deadline.
            delay = (1, 3)[attempt]
            if exc.response is not None:
                retry_after = exc.response.headers.get('Retry-After', '')
                if retry_after.isdigit():
                    if int(retry_after) > 10:
                        raise  # Do not hammer a provider asking for a longer pause.
                    delay = max(delay, int(retry_after))
            time.sleep(delay)


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix='.state-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as out:
            json.dump(data, out, sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def today():
    return datetime.now(ZoneInfo('America/New_York')).date().isoformat()


@contextmanager
def scheduled_lock(name="scheduled_workflows.lock"):
    folder = ROOT / 'data'
    folder.mkdir(exist_ok=True)
    with (folder / name).open('a') as handle:
        os.chmod(handle.name, 0o600)
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


class Workflow:
    """Used only while scheduled_lock is held. Never automatically retries permanent failures."""
    def __init__(self, name):
        self.path = ROOT / 'data/automation_reliability' / (name + '.json')
        self.name = name
        previous = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.state = previous if previous.get('day') == today() else {
            'day': today(), 'runs': 0, 'stages': {}, 'status': 'pending'}

    @property
    def completed(self):
        return self.state['status'] == 'completed'

    def start(self):
        if self.state['runs'] >= MAX_RUNS_PER_DAY:
            self.state.update(status='attention', updated_at=timestamp())
            self.save()
            return False
        self.state.update(runs=self.state['runs'] + 1, status='running', updated_at=timestamp())
        self.save()
        return True

    def save(self):
        atomic_json(self.path, self.state)

    def stage(self, key, function):
        prior = self.state['stages'].get(key, {})
        if prior.get('status') in {'completed', 'attention'}:
            return 0 if prior['status'] == 'completed' else 1
        self.state['stages'][key] = {'status': 'running', 'started_at': timestamp()}
        self.save()
        try:
            code = function()
        except Exception as exc:
            import sqlite3
            code = TEMPORARY if transient(exc) or (isinstance(exc, sqlite3.OperationalError) and 'locked' in str(exc).lower()) else 1
        status = 'completed' if code == 0 else 'retryable' if code == TEMPORARY else 'attention'
        self.state['stages'][key] = {'status': status, 'finished_at': timestamp()}
        self.save()
        return code

    def finish(self):
        statuses = {s['status'] for s in self.state['stages'].values()}
        code = TEMPORARY if statuses & {'running', 'retryable'} else 1 if 'attention' in statuses else 0
        self.state.update(status='retryable' if code == TEMPORARY else 'attention' if code else 'completed', updated_at=timestamp())
        if self.state['runs'] >= MAX_RUNS_PER_DAY and code == TEMPORARY:
            self.state['status'] = 'attention'
            code = 1
        self.save()
        return code


def process(command, *, cwd, log_path, timeout):
    """Kill the whole subprocess group on timeout, avoiding orphaned model workers."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open('w') as log:
        os.chmod(log_path, 0o600)
        try:
            child = subprocess.Popen(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                                     start_new_session=True)
        except FileNotFoundError:
            return 1
        except OSError:
            return TEMPORARY
        try:
            code = child.wait(timeout=timeout)
            return TEMPORARY if code < 0 else code
        except subprocess.TimeoutExpired:
            for sig, delay in ((signal.SIGTERM, 3), (signal.SIGKILL, 3)):
                try:
                    os.killpg(child.pid, sig)
                except ProcessLookupError:
                    pass
                try:
                    child.wait(timeout=delay)
                except subprocess.TimeoutExpired:
                    continue
                # Kill any descendants still in the group even if its leader exited.
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                break
            return TEMPORARY


def health(root=ROOT):
    """One actionable summary, no email/desktop notifications or repeated event spam."""
    notices = []
    for path in sorted((root / 'data/automation_reliability').glob('*.json')):
        if path.stem not in {'search', 'resumes'}:
            continue
        try:
            state = json.loads(path.read_text())
        except (ValueError, OSError):
            notices.append('Automation status could not be read; check local logs.')
            continue
        label = 'Scheduled search' if path.stem.startswith('search') else 'Resume preparation'
        if state.get('status') == 'attention':
            notices.append(label + ' needs review; completed work has been preserved.')
        elif state.get('status') == 'retryable' and state.get('day', '') < today():
            notices.append(label + ' did not recover; check its last run.')
    feed_path = root / 'data/automation_reliability/feeds.json'
    if feed_path.exists():
        try:
            feeds = json.loads(feed_path.read_text())
            count = sum(bool(f.get('failed')) and f.get('consecutive_days', 0) >= 3 for f in feeds.values())
            if count:
                notices.append(f'{count} job feeds remain unavailable; working sources continue searching.')
        except (ValueError, OSError):
            notices.append('Job feed status could not be read; check local logs.')
    failures = failed_assessments(root)
    if failures:
        notices.append(f'{len(failures)} job assessment(s) need review; invalid content is not automatically retried.')
    # No alert before the new runner has ever been activated. Use a one-hour grace.
    if (root / 'data/automation_reliability/search.json').exists():
        local = datetime.now().astimezone()
        for name, hour, minute in [('search', 8, 0), ('resumes', 9, 30)]:
            if (local.hour, local.minute) < (hour, minute):
                continue
            path = root / 'data/automation_reliability' / (name + '.json')
            try:
                state = json.loads(path.read_text()) if path.exists() else {}
                if state.get('day', '') < today():
                    notices.append(('Search' if name == 'search' else 'Resume preparation') + ' has no recorded run today; check its scheduled task.')
                elif state.get('status') == 'running' and state.get('updated_at'):
                    age = datetime.now(timezone.utc) - datetime.fromisoformat(state['updated_at'])
                    if age.total_seconds() > 7200:
                        notices.append('A scheduled run has not recorded completion; check local activity.')
            except (OSError, ValueError):
                pass
    return notices


def daily_selection(name, select_ids):
    """A stable daily batch prevents retries from increasing daily AI/document volume."""
    path = ROOT / 'data/automation_reliability' / (name + '_selection.json')
    record = json.loads(path.read_text()) if path.exists() else {}
    if record.get('day') != today():
        record = {'day': today(), 'ids': select_ids()}
        atomic_json(path, record)
    return record['ids']


def record_feed(key, error=None):
    """One small receipt per provider/board; count distinct failed days, not retries."""
    with scheduled_lock('feed_health.lock') as free:
        if not free:
            return
        path = ROOT / 'data/automation_reliability/feeds.json'
        record = json.loads(path.read_text()) if path.exists() else {}
        prior = record.get(key, {})
        count = prior.get('consecutive_days', 0) if error else 0
        if error and prior.get('last_failed_day') != today():
            count += 1
        record[key] = {'failed': error is not None, 'temporary': transient(error) if error else False,
                       'consecutive_days': count, 'last_failed_day': today() if error else None,
                       'checked_at': timestamp()}
        atomic_json(path, record)


def failed_assessments(root=ROOT):
    """Read failure facts without reclassifying or changing any existing assessment."""
    import sqlite3
    path = root / 'data/jobs.db'
    if not path.exists():
        return []
    try:
        with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=1) as db:
            return [r[0] for r in db.execute("SELECT job_id FROM match_verifications WHERE status='needs_review' AND attempted_score IS NULL AND attempts>0 ORDER BY job_id")]
    except sqlite3.Error:
        return []


def activity(root=ROOT):
    result = []
    for name, label in [('search', 'Scheduled search'), ('resumes', 'Resume preparation')]:
        path = root / 'data/automation_reliability' / (name + '.json')
        if not path.exists():
            continue
        try:
            state = json.loads(path.read_text())
            stages = [{'name': key, 'status': val.get('status', 'unknown')}
                      for key, val in state.get('stages', {}).items() if val.get('status') != 'completed']
            result.append({'label': label, 'day': state.get('day'), 'status': state.get('status'), 'stages': stages})
        except (ValueError, OSError):
            result.append({'label': label, 'day': '', 'status': 'Status unavailable', 'stages': []})
    return result
