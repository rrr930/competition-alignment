#!/usr/bin/env python3
"""Run preflight with a reusable, isolated dependency environment (Python 3.10+)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import venv

SKILL = Path(__file__).resolve().parent.parent
PROBE = "import pymupdf, docx, pypdf; from importlib.metadata import version; print(version('PyMuPDF'), version('python-docx'), version('pypdf'))"


def run(command, **kwargs):
    return subprocess.run([str(x) for x in command], check=True, **kwargs)


def prepare(work, offline=False):
    if sys.version_info < (3, 10):
        raise RuntimeError('需要 Python 3.10 或更高版本，请由宿主选用已有兼容解释器。')
    work = Path(work).resolve()
    if work == SKILL or SKILL in work.parents:
        raise RuntimeError('工作目录必须位于 Skill 安装目录之外。')
    runtime = work / '.competition-alignment-runtime'
    marker = runtime / 'owner.json'
    expected = {'owner': 'competition-alignment', 'schema': 1}
    if runtime.exists():
        if runtime.is_symlink() or not marker.is_file() or json.loads(marker.read_text(encoding='utf-8')) != expected:
            raise RuntimeError('运行环境目录已存在但不是本启动器创建的，请另选工作目录；不会覆盖。')
    else:
        if offline:
            raise RuntimeError('首次运行尚未初始化；离线模式不会下载依赖。')
        runtime.mkdir(parents=True)
        marker.write_text(json.dumps(expected), encoding='utf-8')
    python = runtime / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not python.is_file():
        if offline:
            raise RuntimeError('运行环境未完整创建；请联网重新初始化。')
        venv.EnvBuilder(with_pip=False).create(runtime)
    requirements = SKILL / 'requirements.txt'
    digest = hashlib.sha256(requirements.read_bytes()).hexdigest()
    receipt = runtime / 'ready.json'
    ready = json.loads(receipt.read_text(encoding='utf-8')) if receipt.is_file() else {}
    probe = subprocess.run([str(python), '-I', '-c', PROBE], capture_output=True, text=True)
    if probe.returncode or ready.get('requirements_sha256') != digest:
        if offline:
            raise RuntimeError('依赖缺失或版本要求有变化；离线模式不会安装，请联网重新初始化。')
        print('首次准备检查依赖，安装到本次工作目录的独立环境。', file=sys.stderr, flush=True)
        pip = subprocess.run([str(python), '-I', '-m', 'pip', '--version'], capture_output=True)
        if pip.returncode:
            run([python, '-I', '-m', 'ensurepip', '--upgrade'])
        run([python, '-I', '-m', 'pip', 'install', '--disable-pip-version-check', '--only-binary=:all:', '-r', requirements])
        probe = run([python, '-I', '-c', PROBE], capture_output=True, text=True)
        receipt.write_text(json.dumps({'requirements_sha256': digest, 'versions': probe.stdout.strip()}, ensure_ascii=False), encoding='utf-8')
    return python, work


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', required=True, help='本次材料检查的工作目录')
    parser.add_argument('--offline', action='store_true', help='禁止初始化下载，仅复用已就绪环境')
    parser.add_argument('command', nargs=argparse.REMAINDER, help='-- 后传 preflight 子命令；省略时仅初始化')
    args = parser.parse_args()
    try:
        python, work = prepare(args.work, args.offline)
        command = args.command[1:] if args.command[:1] == ['--'] else args.command
        if command:
            return subprocess.call([str(python), str(SKILL / 'scripts/preflight.py'), *command], cwd=work)
        print(json.dumps({'ok': True, 'python': str(python), 'work': str(work)}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
