"""The runner appends completed checks. The site requires an exact input match."""
import json
import os
from pathlib import Path


def inputs(rows):
    return [[hex(value) for value in row] for row in rows]


def record(key, cases, mode, outcomes):
    target = os.environ.get('FIAT_PROPERTY_REPORT')
    if target:
        if len(cases) != len(outcomes):
            raise ValueError(f'{key}: incomplete results')
        with Path(target).open('a') as out:
            print(json.dumps(dict(key=key, commit=os.environ['GITHUB_SHA'],
                                  run=os.environ['GITHUB_RUN_ID'], cases=cases,
                                  mode=mode, outcomes=outcomes), separators=(',', ':')), file=out)


def verified(path, commit, run, entries):
    """Accept a complete snapshot or none. Check the actual rows, including order."""
    expected = {v['key']: v['cases'] for entry in entries.values() for v in entry['variants']}
    results = {}
    with path.open() as src:
        for line in src:
            row = json.loads(line)
            key = row['key']
            if (row['commit'] != commit or row['run'] != run or key in results
                    or row['cases'] != expected.get(key)
                    or not isinstance(row['mode'], str)
                    or not isinstance(row['outcomes'], list)
                    or len(row['outcomes']) != len(row['cases'])
                    or not all(isinstance(o, dict) for o in row['outcomes'])):
                raise ValueError(f'mismatched property result: {key}')
            results[key] = dict(commit=commit, run=run, mode=row['mode'], outcomes=row['outcomes'])
    if expected.keys() != results.keys():
        raise ValueError('incomplete property report')
    return results
