#!/usr/bin/env python3
"""Run the standalone ResourceLoader experiment and preserve evidence as JSON."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
SUMMARY = {
    'completed': 'Successful request/get pairs',
    'failures': 'Failures',
    'cache_observations': 'Cache-retention observations (NOT a leak count)',
}
LEAK_WARNING = re.compile(
    r'^WARNING:[ \t]+(?:\d+[ \t]+)?ObjectDB instances?[ \t]+(?:(?:was|were)[ \t]+)?leaked at exit\b',
    re.M,
)


def analyze(log, exit_code, expected, timed_out=False):
    counts = {}
    for key, label in SUMMARY.items():
        matches = re.findall(r'^' + re.escape(label) + r':\s*(\d+)\s*$', log, re.M)
        counts[key] = int(matches[0]) if len(matches) == 1 else None
    leak_warning = bool(LEAK_WARNING.search(log))
    errors = bool(re.search(r'^\s*(?:SCRIPT ERROR|ERROR):', log, re.M))
    complete = (not timed_out and exit_code == 0 and not errors
                and counts['completed'] == expected and counts['failures'] == 0
                and counts['cache_observations'] is not None
                and counts['cache_observations'] <= expected)
    return dict(counts, exit_code=exit_code, timed_out=timed_out,
                expected=expected, leak_warning=leak_warning, engine_errors=errors,
                status=('inconclusive' if not complete else
                        'completed_with_leak_warning' if leak_warning else 'completed'))


def execute(command, profile, timeout):
    env = os.environ.copy()
    for key, name in [('XDG_CONFIG_HOME', 'config'), ('XDG_DATA_HOME', 'data'),
                      ('XDG_CACHE_HOME', 'cache')]:
        path = profile / name
        path.mkdir(parents=True, exist_ok=True)
        env[key] = str(path)
    start = time.monotonic()
    try:
        result = subprocess.run(command, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=timeout, check=False)
        return result.stdout.decode('utf-8', 'replace'), result.returncode, False, time.monotonic() - start
    except subprocess.TimeoutExpired as exc:
        return (exc.stdout or b'').decode('utf-8', 'replace'), None, True, time.monotonic() - start
    except OSError as exc:
        message = f'ERROR: Could not start Godot: {exc.strerror or type(exc).__name__}\n'
        return message, None, False, time.monotonic() - start


def bounded(minimum, maximum):
    def parse(value):
        n = int(value)
        if not minimum <= n <= maximum:
            raise argparse.ArgumentTypeError(f'expected {minimum}..{maximum}')
        return n
    return parse


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--godot', default='godot', help='Godot executable or absolute path')
    parser.add_argument('--cycles', type=bounded(1, 1000), default=60)
    parser.add_argument('--batch-size', type=bounded(1, 12), default=12)
    parser.add_argument('--repeats', type=bounded(1, 30), default=3)
    parser.add_argument('--timeout', type=bounded(1, 1800), default=180, help='seconds per process')
    parser.add_argument('--output', type=Path, required=True, help='new directory for evidence')
    args = parser.parse_args(argv)
    godot = shutil.which(args.godot)
    if not godot:
        parser.error('Godot executable not found')
    try:
        args.output.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        parser.error('output directory already exists; choose a fresh directory')
    report = {'schema_version': 1, 'cycles': args.cycles, 'batch_size': args.batch_size,
              'expected_per_run': 12 * args.cycles, 'runs': [], 'isolation': 'fresh process; XDG profile on Unix'}
    with tempfile.TemporaryDirectory(prefix='godot-probe-') as tmp:
        work = Path(tmp)
        project = work / 'repro'
        shutil.copytree(ROOT / 'repro', project, ignore=shutil.ignore_patterns('.godot'))
        base = [godot, '--headless', '--path', str(project)]
        log, code, timed_out, seconds = execute(base + ['--editor', '--import'], work / 'import', args.timeout)
        (args.output / 'import.log').write_text(log, encoding='utf-8')
        report['import'] = {'exit_code': code, 'timed_out': timed_out, 'seconds': round(seconds, 3)}
        if code == 0 and not timed_out and not re.search(r'^\s*(?:SCRIPT ERROR|ERROR):', log, re.M):
            for i in range(1, args.repeats + 1):
                log, code, timed_out, seconds = execute(base + ['--verbose', '--fixed-fps', '60', '--script', 'probe.gd', '--',
                    f'--cycles={args.cycles}', f'--batch-size={args.batch_size}'], work / f'profile-{i}', args.timeout)
                name = f'run-{i:02d}.log'
                (args.output / name).write_text(log, encoding='utf-8')
                result = analyze(log, code, 12 * args.cycles, timed_out)
                result.update(log=name, seconds=round(seconds, 3))
                report['runs'].append(result)
                print(f"{name}: {result['status']}")
    (args.output / 'summary.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    # The experiment may successfully observe the suspected engine warning. Report it,
    # but do not conflate an observed warning with a failed experimental execution.
    return 0 if len(report['runs']) == args.repeats and all(r['status'] != 'inconclusive' for r in report['runs']) else 1


if __name__ == '__main__':
    raise SystemExit(main())
