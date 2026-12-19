"""Counterfactual grammar checks. Temporary models never enter code generation."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def observe(path):
    sys.path.insert(0, str(Path("tools").resolve()))
    from llvm_grammar import binary_domains, dag, learn
    from llvm_parameters import conditional, discover

    targets, _ = binary_domains(dag.means.Lib(path))
    states, edges = learn(targets)
    ops = sorted(targets)
    descriptions = ["x", "y"]
    for state in states[2:]:
        a, b = descriptions[state.left], descriptions[state.right]
        descriptions.append(f"{ops[state.op]}({a},{b})")
    rules = list(discover(targets))
    chains = {key for family, key, _ in rules if family == "chain"}
    guards = list(conditional(targets, chains))
    print(json.dumps([ops, descriptions, len(edges), rules, guards]))


def check():
    src = Path("lib/x64.fi").read_text().replace(
        '"gen/x64-ext.fi"', f'"{Path("lib/gen/x64-ext.fi").resolve()}"')
    marker = "@cost 1\nrule add d:reg, s:reg => x.rr 0x01, s, d"
    assert src.count(marker) == 1
    a = src.index(marker)
    b = src.index("\nend", a)
    variants = {
        "control": src,
        "price": src.replace(marker, marker.replace("@cost 1", "@cost 20")),
        "effect": src[:a] + src[a:b].replace("r = (a + b)", "r = (a ^ b)") + src[b:],
    }
    with tempfile.TemporaryDirectory() as tmp:
        for name, text in variants.items():
            # The model server caches by path. Isolate solver state too.
            path = Path(tmp) / f"{name}.fi"
            path.write_text(text)
            ops, descriptions, edges, rules, guards = json.loads(subprocess.check_output(
                [sys.executable, __file__, str(path)], text=True))
            if name == "control":
                baseline, symbols = set(descriptions), ops
                assert "add" in ops
                original = rules, guards
            else:
                assert set(descriptions) != baseline
                if name == "price":
                    assert ops == symbols and (rules, guards) != original
                else:
                    assert "add" not in ops
            print(name, len(ops), "symbols,", edges, "productions,",
                  len(baseline.difference(descriptions)), "control states displaced,",
                  len(rules), "parameter rules,", len(guards), "guards", flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        check()
    else:
        observe(sys.argv[1])
