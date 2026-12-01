"""Offline Git-only release inventory. Never opens applicant records or secrets.

This inventory is deliberately separate from live application readiness.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import subprocess


def tracked_paths(root: Path) -> set[str]:
    data=subprocess.check_output(['git','-C',str(root),'ls-files','-z'],stderr=subprocess.PIPE)
    return {p.decode('utf-8','replace') for p in data.split(b'\0') if p}


def inventory(root: Path) -> dict:
    tracked=tracked_paths(root)
    active_python=sorted(p.relative_to(root).as_posix() for p in (root/'app').rglob('*.py') if not any(mark in p.name for mark in ('backup','before','old')) and '__pycache__' not in p.parts)
    active_templates=sorted(p.relative_to(root).as_posix() for p in (root/'app/templates').glob('*.html') if not any(mark in p.name for mark in ('backup','before','old')))
    required_entrypoints=['agent_launch.py','daily_job_agent.py']
    systemd_units=sorted(p.relative_to(root).as_posix() for p in (root/'systemd').glob('*') if p.is_file())
    def missing(paths):return sorted(set(paths)-tracked)
    return {
      'active_python_module_count':len(active_python),
      'missing_python_modules':missing(active_python),
      'missing_active_templates':missing(active_templates),
      'missing_entrypoints':missing(required_entrypoints),
      'missing_systemd_units':missing(systemd_units),
      'requirements_manifest_present':any(s in tracked for s in ('requirements.txt','pyproject.toml')),
      'private_configuration_expected':True,
      'standalone_installation_verified':False,
    }


def main(argv=None):
    p=argparse.ArgumentParser(description='Compare live working source to Git tracked files without inspecting private data')
    p.add_argument('--strict',action='store_true',help='Return failure if a reproducible-installation prerequisite is missing')
    p.add_argument('--json',action='store_true')
    args=p.parse_args(argv)
    root=Path(__file__).resolve().parents[1]
    result=inventory(root)
    print(json.dumps(result,indent=2) if args.json else '\n'.join(f'{k}: {v}' for k,v in result.items()))
    incomplete=bool(result['missing_python_modules'] or result['missing_active_templates'] or result['missing_entrypoints'] or result['missing_systemd_units'] or not result['requirements_manifest_present'])
    return int(args.strict and incomplete)

if __name__=='__main__':raise SystemExit(main())
