#!/usr/bin/env python3
"""Run every VoidLink test with no one at the iPad or the PC, then put the everyday copy back.

    python3 linux/test_all.py              # everything
    python3 linux/test_all.py --no-stream  # leave the PC alone: no stream, so no audio switch or test window

Exits non-zero if anything fails, and prints each failure's report. stream.json is left out on purpose,
because its "iPad laptop" app turns the PC's monitors off.
"""
import argparse
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IPADCTL_DIR = os.path.expanduser('~/Projects/ipadctl')
IPADCTL = os.path.expanduser('~/.local/bin/ipadctl')
TOOLS_PYTHON = os.path.expanduser('~/.local/share/uv/tools/pymobiledevice3/bin/python')
IPA = 'linux/build/release/VoidLink.ipa'
DEVICE_SCENARIOS = ['smoke', 'layout-editor', 'discovery']
STREAM_SCENARIOS = ['stream-input', 'stream-desktop']


def run(name, command, cwd=ROOT):
    started = time.monotonic()
    print(f'=== {name}', flush=True)
    process = subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    warnings = []
    for line in process.stdout:
        print(line, end='', flush=True)
        if line.startswith('WARNING '):
            warnings.append(line[len('WARNING '):].strip())
    passed = process.wait() == 0
    return {'name': name, 'passed': passed, 'seconds': round(time.monotonic() - started), 'warnings': warnings}


def preflight(stream):
    """Reasons the run can't start, so a missing cable doesn't look like a failing app."""
    problems = []
    if not subprocess.run(['idevice_id', '-l'], capture_output=True, text=True).stdout.strip():
        problems.append('the iPad is not on USB')
    if stream:
        outputs = subprocess.run(['kscreen-doctor', '-j'], capture_output=True, text=True).stdout
        try:
            if not any(o.get('enabled') for o in json.loads(outputs).get('outputs', [])):
                problems.append('the PC has no display on, and Sunshine needs one')
        except json.JSONDecodeError:
            problems.append('could not read the PC\'s displays from kscreen-doctor')
        if subprocess.run(['pgrep', '-x', 'sunshine'], capture_output=True).returncode != 0:
            problems.append('Sunshine is not running')
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--no-stream', action='store_true')
    args = parser.parse_args()
    stream = not args.no_stream

    problems = preflight(stream)
    if problems:
        sys.exit('cannot start: ' + '; '.join(problems))

    results = [
        run('ipadctl host tests', [TOOLS_PYTHON, '-m', 'unittest', 'tests.test_host'], cwd=IPADCTL_DIR),
        run('input recorder tests', [sys.executable, 'linux/tests/test_host_input.py']),
        run('build', [sys.executable, 'linux/update.py', '--no-install']),
    ]
    if results[-1]['passed']:
        results.append(run('ipadctl pipeline', [IPADCTL, 'selftest']))
        for scenario in DEVICE_SCENARIOS + (STREAM_SCENARIOS if stream else []):
            results.append(run(scenario, [IPADCTL, 'test', f'linux/tests/{scenario}.json', '--app', IPA]))
        # Always, so that a failed run doesn't leave the agent copy as the app you use.
        results.append(run('restore everyday copy', [IPADCTL, 'install', '--no-agent', IPA]))

    print('\n=== results')
    for r in results:
        print(f'{"pass" if r["passed"] else "FAIL"}  {r["name"]} ({r["seconds"]}s)')
        for warning in r['warnings']:
            print(f'      not checked: {warning}')
    if not all(r['passed'] for r in results):
        sys.exit(1)
    unchecked = any(r['warnings'] for r in results)
    print('everything that ran passed, with the checks above left undone' if unchecked else 'everything passed')


if __name__ == '__main__':
    main()
