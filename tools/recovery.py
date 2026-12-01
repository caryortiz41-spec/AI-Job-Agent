#!/usr/bin/env python3
"""Offline recovery bundles. Never starts/imports the application or restores live files."""
import argparse, ast, hashlib, json, os, platform, shutil, sqlite3, subprocess, sys, tarfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED = {'backups', '.git', '.version-control', '.agents', '.codex', '.aws', '__pycache__'}

def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''): h.update(block)
    return h.hexdigest()

def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True)+'\n')
    path.chmod(0o600)

def database_check(path):
    with sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True) as db:
        db.execute('PRAGMA query_only=ON')
        result = db.execute('PRAGMA integrity_check').fetchone()[0]
        if result != 'ok': raise RuntimeError('SQLite integrity failed')
        return len(db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall())

def paths():
    for folder, dirs, files in os.walk(ROOT, followlinks=False):
        rel = Path(folder).relative_to(ROOT)
        dirs[:] = [d for d in dirs if d not in EXCLUDED]
        for name in files + [d for d in dirs if (Path(folder)/d).is_symlink()]:
            p = Path(folder)/name
            r = p.relative_to(ROOT)
            if r.as_posix() in {'data/jobs.db','data/jobs.db-wal','data/jobs.db-shm','data/jobs.db-journal'}: continue
            if p.is_file() or p.is_symlink(): yield p, r

def inventory(root):
    records = {}
    for folder, dirs, files in os.walk(root, followlinks=False):
        for name in files + [d for d in dirs if (Path(folder)/d).is_symlink()]:
            p = Path(folder)/name; r = p.relative_to(root).as_posix()
            records[r] = {'mode': oct(p.lstat().st_mode & 0o7777), **({'link': os.readlink(p)} if p.is_symlink() else {'sha256': sha(p), 'size': p.stat().st_size})}
    return records

def create(destination):
    if destination.exists(): raise ValueError('Destination already exists; never overwrite a checkpoint')
    destination.mkdir(parents=True, mode=0o700)
    private = destination/'private'; private.mkdir(mode=0o700)
    stage = destination/'.stage'; stage.mkdir(mode=0o700)
    app = stage/'application'; app.mkdir(mode=0o700)
    secrets = stage/'private-configuration'; secrets.mkdir(mode=0o700)
    stable = []
    for p,r in paths():
        target = (secrets if 'config' in r.parts or r.parts[0]=='logs' or r.name=='smtp_password' or r.name=='.env' or r.name.startswith('.env.') else app)/r
        target.parent.mkdir(parents=True, exist_ok=True)
        before = p.lstat()
        shutil.copy2(p,target,follow_symlinks=False)
        after = p.lstat()
        if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns): raise RuntimeError('Source changed during backup; retry in a quiet window')
        stable.append((p,after.st_size,after.st_mtime_ns))
    for tree in (app, secrets):
        for folder, dirs, files in os.walk(tree, followlinks=False):
            source = ROOT/Path(folder).relative_to(tree)
            if source.is_dir(): shutil.copystat(source, folder)
    db_path = app/'data/jobs.db'; db_path.parent.mkdir(exist_ok=True)
    with sqlite3.connect((ROOT/'data/jobs.db').as_uri()+'?mode=ro',uri=True) as src, sqlite3.connect(db_path) as dst: src.backup(dst)
    shutil.copystat(ROOT/'data/jobs.db',db_path)
    tables = database_check(db_path)
    units = stage/'installed-systemd'; units.mkdir(mode=0o700)
    base = Path.home()/'.config/systemd/user'
    for p in base.rglob('ai-job-agent*'):
        if p.is_file() or p.is_symlink():
            t = units/p.relative_to(base); t.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(p,t,follow_symlinks=False)
    dependencies = subprocess.run([str(ROOT/'.venv/bin/python'),'-B','-m','pip','freeze','--all'],capture_output=True,text=True,check=True).stdout
    (stage/'requirements-baseline.txt').write_text(dependencies)
    write_json(stage/'environment.json',{'python':sys.version,'platform':platform.platform(),'base_interpreter':os.path.realpath(ROOT/'.venv/bin/python'),'created_utc':datetime.now(timezone.utc).isoformat(),'database_tables':tables,'excluded':sorted(EXCLUDED),'note':'Virtual environment included. OS packages and Ollama model blobs are external prerequisites. Existing historical backups excluded.'})
    for p,size,mtime in stable:
        s=p.lstat()
        if (s.st_size,s.st_mtime_ns)!=(size,mtime): raise RuntimeError('Source changed while capturing; checkpoint not verified')
    write_json(stage/'files.json',inventory(stage))
    with tarfile.open(destination/'recovery.tar.gz','w:gz',dereference=False) as tar:
        for name in ['application','installed-systemd','requirements-baseline.txt','environment.json']:
            tar.add(stage/name,arcname=name)
    with tarfile.open(private/'configuration.tar.gz','w:gz',dereference=False) as tar:tar.add(secrets,arcname='private-configuration')
    shutil.copy2(stage/'files.json',destination/'files.json')
    for p in [destination/'recovery.tar.gz',private/'configuration.tar.gz',destination/'files.json']:p.chmod(0o600)
    shutil.rmtree(stage)
    seal(destination)
    print('Recovery bundle created:',destination)

def seal(destination):
    write_json(destination/'SHA256SUMS.json',{p.relative_to(destination).as_posix():sha(p) for p in destination.rglob('*') if p.is_file() and p.name!='SHA256SUMS.json'})

def verify(destination):
    for name,expected in json.loads((destination/'SHA256SUMS.json').read_text()).items():
        if sha(destination/name)!=expected: raise RuntimeError('Bundle checksum mismatch')
    print('All bundle SHA-256 checksums match')

def restore_test(destination,target):
    verify(destination)
    if target.exists():raise ValueError('Test directory must not exist')
    if target==ROOT or ROOT in target.parents and 'backups' not in target.relative_to(ROOT).parts:raise ValueError('Use an isolated backup/test directory')
    target.mkdir(parents=True,mode=0o700)
    for archive in [destination/'recovery.tar.gz',destination/'private/configuration.tar.gz']:
        with tarfile.open(archive) as tar:
            # Archives are locally generated, checksum-verified and private. Absolute venv
            # symlinks are preserved, but never followed/executed during this test.
            for member in tar.getmembers():
                path=Path(member.name)
                if path.is_absolute() or '..' in path.parts:raise ValueError('Unsafe archive path')
            tar.extractall(target,filter='fully_trusted')
    expected=json.loads((destination/'files.json').read_text())
    actual=inventory(target)
    if actual!=expected:raise RuntimeError('Restored file contents, modes or symlinks differ')
    app=target/'application'; tables=database_check(app/'data/jobs.db')
    count=0
    for p in (app/'app').rglob('*.py'):
        ast.parse(p.read_text(),filename=str(p)); count+=1
    with sqlite3.connect((app/'data/jobs.db').as_uri()+'?mode=ro',uri=True) as src, sqlite3.connect(':memory:') as restored:
        src.backup(restored)
        assert restored.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    result={'file_entries_verified':len(expected),'sqlite_integrity':'ok','sqlite_tables':tables,'python_sources_parsed':count,'database_restore_to_memory':'passed','application_executed':False,'network_or_communications':False,'production_modified':False,'limitations':'No application runtime, HTTP, service or reboot test. No application code imported or executed.'}
    write_json(destination/'restoration-test.json',result);seal(destination)
    print(json.dumps(result,indent=2))

if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['create','verify','restore-test','seal'])
    parser.add_argument('bundle',type=lambda x:Path(x).resolve())
    parser.add_argument('--target',type=lambda x:Path(x).resolve())
    args=parser.parse_args()
    if args.action=='create':create(args.bundle)
    elif args.action=='verify':verify(args.bundle)
    elif args.action=='seal':seal(args.bundle)
    elif args.target:restore_test(args.bundle,args.target)
    else:parser.error('--target is required for restore-test')
