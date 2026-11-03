#!/usr/bin/env python3
"""Build VoidLink and put it on the iPad in one step.

    python3 linux/update.py                     # everyday copy, with no test agent
    python3 linux/update.py --test smoke        # test with the agent, then put the everyday copy back if it passes
    python3 linux/update.py --test smoke --keep-agent   # leave the agent copy installed afterwards
    python3 linux/update.py --no-install        # only build and package

Stream tests start a real session on the PC, so see "Tests that affect the PC" in linux/README.md first.
"""
import argparse
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IPADCTL = os.path.expanduser('~/.local/bin/ipadctl')


def step(name, command):
    started = time.monotonic()
    result = subprocess.run(command, cwd=ROOT)
    print(f'--- {name}: {time.monotonic() - started:.0f}s')
    if result.returncode != 0:
        sys.exit(f'{name} failed')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--test', help='a scenario name from linux/tests, run with the test agent installed')
    parser.add_argument('--keep-agent', action='store_true', help='leave the agent copy installed after --test')
    parser.add_argument('--no-install', action='store_true')
    parser.add_argument('--debug', action='store_true', help='-Onone build')
    args = parser.parse_args()

    config = 'debug' if args.debug else 'release'
    build = [sys.executable, 'linux/build.py'] + (['--debug'] if args.debug else [])
    step('build', build)
    step('package', [sys.executable, 'linux/package.py', f'linux/build/{config}'])
    ipa = f'linux/build/{config}/VoidLink.ipa'
    if args.no_install:
        print(ipa)
        return
    if args.test:
        # A failed test exits here, which leaves the agent copy installed for looking into the failure.
        step('test', [IPADCTL, 'test', f'linux/tests/{args.test}.json', '--app', ipa])
    if not args.test or not args.keep_agent:
        step('install', [IPADCTL, 'install', '--no-agent', ipa])


if __name__ == '__main__':
    main()
