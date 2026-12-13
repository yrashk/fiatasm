#!/usr/bin/env python3
"""A stale or partial snapshot must never mark any case passed."""
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from property_report import inputs, record, verified


def main():
    cases = inputs([(2**64-1,), (0,)])
    assert cases == [['0xffffffffffffffff'], ['0x0']]
    entries = {'rule': {'variants': [dict(key=k, cases=cases) for k in ('a','b')]}}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'test.jsonl'
        with patch.dict(os.environ, FIAT_PROPERTY_REPORT=str(path), GITHUB_SHA='sha', GITHUB_RUN_ID='2'):
            for k in ('a', 'b'):
                record(k, cases, 'QEMU', [{'x': '0x2'}, {}])
        good = verified(path, 'sha', '2', entries)
        assert good['a']['outcomes'][0] == {'x': '0x2'}
        a, b = map(json.loads, path.read_text().splitlines())
        for rows in ([a], [a, b, b], [a, dict(b, commit='old')], [a, dict(b, run='1')],
                     [a, dict(b, cases=cases[::-1])], [a, dict(b, outcomes=[])],
                     [a, dict(b, key='unknown')]):
            path.write_text(''.join(json.dumps(row)+'\n' for row in rows))
            try:
                verified(path, 'sha', '2', entries)
            except ValueError:
                continue
            raise AssertionError(rows)
    print('property reports: matched exact inputs and rejected seven incomplete or mismatched sets')


if __name__ == '__main__':
    main()
