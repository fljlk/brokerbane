#!/usr/bin/env python3
"""List what upstream f*ck_data_brokers changed since brokerbane forked it, so fixes can be ported by hand.

    python scripts/upstream_changes.py            # commits on upstream main after the forked commit
    python scripts/upstream_changes.py --diff     # also print each forked file's patch

The forked commit is read from NOTICE. Upstream paths are shown next to the brokerbane file they map to.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

REPO = 'gary23w/f-ck_data_brokers'
ROOT = Path(__file__).resolve().parent.parent


def forked_commit() -> str:
    match = re.search(r'Forked:\s+commit ([0-9a-f]{40})', (ROOT / 'NOTICE').read_text(encoding='utf-8'))
    if not match:
        raise SystemExit('NOTICE does not name the forked commit.')
    return match.group(1)


def ours(path: str) -> str:
    if path.startswith('src/fuck_data_brokers/'):
        return 'brokerbane/core/' + path.removeprefix('src/fuck_data_brokers/')
    if path.startswith('tests/'):
        return 'tests/core/' + path.removeprefix('tests/')
    if path == 'policy.md':
        return 'POLICY.md'
    return '(not forked)'


def compare(base: str, head: str) -> dict:
    url = f'https://api.github.com/repos/{REPO}/compare/{base}...{head}'
    request = urllib.request.Request(url, headers={'accept': 'application/vnd.github+json', 'user-agent': 'brokerbane-upstream-check'})
    with urllib.request.urlopen(request, timeout=60) as response:  # nosec B310: fixed https host
        return json.load(response)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--head', default='main', help='upstream branch or commit to compare with (default: main)')
    parser.add_argument('--diff', action='store_true', help='print the patch of each forked file')
    args = parser.parse_args(argv)
    base = forked_commit()
    data = compare(base, args.head)
    commits = data.get('commits', [])
    print(f'Forked at {base[:7]}. Upstream {args.head} is {data.get("ahead_by", len(commits))} commits ahead.')
    for commit in commits:
        print(f'  {commit["sha"][:7]}  {commit["commit"]["message"].splitlines()[0][:100]}')
    files = data.get('files', [])
    if files:
        print('\nFiles changed since the fork:')
    for item in files:
        print(f'  {item["status"]:<9} {item["filename"]:<45} -> {ours(item["filename"])}')
        if args.diff and item.get('patch') and ours(item['filename']) != '(not forked)':
            print(item['patch'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
