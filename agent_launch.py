#!/usr/bin/env python3
"""Isolated, opt-in Codex development agents. Never modify the live service."""
from pathlib import Path
import argparse, json, os, shutil, subprocess, time

ROOT = Path(__file__).resolve().parent
BASE = ROOT / 'agent-workspaces'
SOURCE = ROOT
CODEX = shutil.which('codex')
TASKS = {
  'signature': """You are a source integration engineer. Work ONLY in this isolated copy. Inspect the existing importers, and implement app/signature_direct_search.py with read-only verification of actual U.S. IT job postings from Signature Aviation's public official recruiting endpoint IF verifiably obtainable, plus mocked unit tests. If endpoint cannot be verified, do not invent job data or register a broken source; instead write SIGNATURE_FINDINGS.md documenting exact blocker and test evidence. Do NOT alter daily_job_agent.py or any application policy, do not send applications, do not use paid APIs or bypass protections. Use strict URL host checks, dedupe and salary safeguards. Do not read private credentials or live DB.""",
  'usajobs': """You are a federal jobs integration engineer. Work ONLY in this isolated copy. Investigate official USAJOBS job search access and requirements. Its API has returned 401 without authorization. Build a safe optional adapter only if public authorized API use can be configured without secret hardcoding and without requiring payment; add mock tests and README explaining environment variables and rate limits. If no usable authorized API credentials exist, deliver design, tests/mocked adapter and USAJOBS_FINDINGS.md, not fabricated live listings. Never bypass access controls. Do NOT alter live service, daily_job_agent.py, application submission policy or credentials.""",
  'quality': """You are a release QA engineer. Work ONLY in this isolated copy. Evaluate automated job search and guarded auto-apply reliability; run focused tests without any employer submissions. Deliver RELEASE_AUDIT.md with concrete blockers ordered by impact, verifiable test commands, and suggested fixes. You may add safe regression tests to tests/ without changing submission permissions or sending applications. Do NOT change daily_job_agent.py or production state, do not access secrets or live DB. Identify difference between saved discovery targets and real importers, fail-closed application requirements, and high-impact improvements."""
}

def setup(name):
    dest = BASE / name
    dest.mkdir(parents=True, exist_ok=True)
    # Only version-controlled source is copied; private, untracked data stays on Genesis.
    paths=subprocess.check_output(['git','-C',str(ROOT),'ls-files','-z']).split(b'\0')
    for raw in paths:
        if not raw:continue
        relative=Path(raw.decode('utf-8'))
        if relative.parts[0] not in ('app','tests','tools') and relative.name not in ('daily_job_agent.py','requirements.txt'):
            continue
        if relative.suffix.lower() not in ('.py','.html','.css','.js','.txt'):
            continue
        origin=SOURCE/relative
        if origin.is_symlink() or not origin.is_file():continue
        target=dest/relative
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(origin,target)
    (dest/'data').mkdir(exist_ok=True)
    (dest/'AGENT_TASK.md').write_text(TASKS[name]+'\n')
    (dest/'AGENT_GUARDRAILS.md').write_text('Isolated copy. NEVER submit jobs, change user settings, touch live DB, read any live project config, environment files, or secrets, or make changes outside this workspace. No deployment. Tests must be offline/mock unless explicitly verifying a public read-only endpoint.\n')
    return dest

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=['launch','status'])
    args=parser.parse_args()
    BASE.mkdir(exist_ok=True)
    manifest=BASE/'runs.json'
    if args.command=='status':
        if not manifest.exists():
            print('No agents launched');return
        jobs=json.loads(manifest.read_text())
        for name,item in jobs.items():
            pid=item['pid']
            try:os.kill(pid,0);state='PROCESS PRESENT'
            except ProcessLookupError:state='EXITED'
            print(name,pid,state,'log:',item['log'])
        return
    if manifest.exists():
        print('Existing run exists; check status first. No duplicate launch.');return
    if not CODEX:
        raise SystemExit('Codex CLI is not installed; no agents launched')
    jobs={}
    for name in TASKS:
        dest=setup(name)
        log=BASE/(name+'.log')
        outfile=BASE/(name+'.result.md')
        args_cmd=[CODEX,'exec','--skip-git-repo-check','--sandbox','workspace-write',
                  '-C',str(dest),'--output-last-message',str(outfile),
                  'Read AGENT_TASK.md and AGENT_GUARDRAILS.md. Perform assigned tasks, run targeted tests, and summarize files changed and remaining blockers.']
        out=log.open('w')
        p=subprocess.Popen(args_cmd,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
        out.close()
        jobs[name]={'pid':p.pid,'log':str(log),'workspace':str(dest),'result':str(outfile)}
        print('LAUNCHED',name,'PID',p.pid,'workspace',dest)
    manifest.write_text(json.dumps(jobs,indent=2)+'\n')

if __name__=='__main__':main()
