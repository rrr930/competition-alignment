#!/usr/bin/env python3
"""Connect this verified package to CodeArts user skill discovery, without overwrites."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys

NAME = 'competition-alignment'
SOURCE = Path(__file__).resolve().parent.parent


def contents(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file() and '__pycache__' not in p.parts
            and p.suffix != '.pyc' and p.name != '.redskill-installed'}


def connect(work):
    work = Path(work).resolve()
    target = Path.home() / '.codeartsdoer' / 'skills' / NAME
    if target.is_symlink():
        raise ValueError('目标是符号链接，不自动修改：' + str(target))
    source_hashes = contents(SOURCE)
    if target.exists():
        if contents(target) != source_hashes:
            raise ValueError('已有不同版本，未覆盖；请宿主先核对并备份该技能后更新：' + str(target))
        changed = False
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(SOURCE, target, ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.redskill-installed'))
        changed = True
    if contents(target) != source_hashes:
        raise ValueError('接入后文件校验未通过，请保留现场核查。')
    receipt = {'ok': True, 'source': str(SOURCE), 'target': str(target), 'copied': changed,
               'files': source_hashes, 'native_activation': 'pending_host_verification',
               'next': '由宿主实际调用 skill("competition-alignment")，再运行目标目录 scripts/start.py --work <work>。'}
    work.mkdir(parents=True, exist_ok=True)
    (work / 'codearts-connection.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding='utf-8')
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(connect(args.work), ensure_ascii=False))
    except (OSError, ValueError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
