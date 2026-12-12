"""Check the SSA proof image across a batch boundary, including a call back to ext."""
from itertools import islice
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'spikes'))
import prove_ssa as proof

cases = [next(proof.binary_cases()), *islice(proof.lira_cases(), 63), next(proof.call_cases())]
fiat = 'build/fiat'
whole = proof.assemble_batch(fiat, cases, 0, proof.ORIGIN, True)
assert whole[2], 'expected SSA coverage'
assert proof.assemble(fiat, cases) == whole, 'batching changed code, entry addresses or coverage'
assert proof.assemble(fiat, cases, coverage=False) == (*whole[:2], {}), 'untraced assembly changed the image'
