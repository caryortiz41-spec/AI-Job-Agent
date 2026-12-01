"""Conservative Git-index privacy guard for the private GitHub source mirror.

This inspects staged blobs, not mutable working-tree files. It never prints
matched secrets or personal values and does not send data over the network.
Run before every source publication: python3 -m tools.github_publish_audit
"""
from __future__ import annotations
import argparse
import re
import subprocess
import sys

BLOCKED_PATH_PARTS = {
    '.env', '.ssh', '.aws', '.venv', 'backups', 'resumes', 'data',
    'reports', 'agent-workspaces', 'vendor', '__pycache__',
}
BLOCKED_EXTENSIONS = ('.db', '.sqlite', '.sqlite3', '.pem', '.key', '.p12', '.pfx',
                      '.pdf', '.docx', '.xlsx', '.zip', '.tar', '.gz', '.log')
PATTERNS = {
    'private-key material': re.compile(rb'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----'),
    'credential-like token': re.compile(
        rb'(?i)(?:github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{24,})'),
    'personal email address': re.compile(
        rb'(?i)\b[a-z0-9._%+-]+@(?!example\.(?:com|org|net)\b|example\.invalid(?![a-z0-9.-])|test\.(?:com|org)\b|localhost\b)[a-z0-9.-]+\.[a-z]{2,}\b'),
    'personal name or workstation path': re.compile(
        rb'(?i)(?:\b(?:ca' + b'ry|ro' + b'ry|or' + rb'tiz)\b|/home/or' + rb'tiz\b)'),
    'US phone number': re.compile(
        rb'(?<!\d)(?:\+?1[-. ]?)?\(?\d{3}\)?[-. ]\d{3}[-. ]\d{4}(?!\d)'),
}

def path_reasons(path: str) -> list[str]:
    """Reject hidden local state, credential material, and generated artifacts."""
    parts = path.replace('\\', '/').split('/')
    result = []
    if any(part in BLOCKED_PATH_PARTS or part.startswith('.env.') for part in parts):
        result.append('private/local directory or environment file')
    if path.lower().endswith(BLOCKED_EXTENSIONS):
        result.append('potentially private or generated file type')
    if path.startswith('/') or '..' in parts or not path:
        result.append('noncanonical path')
    return result

def content_reasons(data: bytes) -> list[str]:
    reasons = [name for name, pattern in PATTERNS.items() if pattern.search(data)]
    if b'\x00' in data:
        reasons.append('binary content')
    if len(data) > 1_000_000:
        reasons.append('large file requires explicit review')
    return reasons

def git(*args: str) -> bytes:
    return subprocess.check_output(['git', *args], stderr=subprocess.PIPE)

def scan_index() -> tuple[int, list[tuple[str, list[str]]]]:
    """Audit exactly the blobs staged for commit; never read local file values."""
    paths = git('diff', '--cached', '--name-only', '--diff-filter=ACMR', '-z').split(b'\x00')
    issues = []
    checked = 0
    for raw in paths:
        if not raw:
            continue
        path = raw.decode('utf-8', 'replace')
        checked += 1
        reasons = path_reasons(path)
        if not reasons:
            data = git('show', ':' + path)
            reasons += content_reasons(data)
        if reasons:
            issues.append((path, reasons))
    return checked, issues

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Audit Git-staged files before publishing')
    parser.add_argument('--require-staged', action='store_true', help='Fail if there are no staged files')
    args = parser.parse_args(argv)
    try:
        count, issues = scan_index()
    except (subprocess.CalledProcessError, OSError) as exc:
        print('Staged-content audit could not complete; publication blocked.', file=sys.stderr)
        return 2
    print(f'Git staging audit: {count} staged file(s); {len(issues)} file(s) need review.')
    for path, reasons in issues:
        print(f'BLOCKED {path}: {", ".join(reasons)}')
    if args.require_staged and not count:
        print('No staged files to audit; publication blocked.')
        return 1
    return 1 if issues else 0

if __name__ == '__main__':
    raise SystemExit(main())
