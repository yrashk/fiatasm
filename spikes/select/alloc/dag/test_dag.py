"""Check negative cases and block-local dominance, including deferred loads."""

import subprocess
import means
from bind import equal, meaning
from late import validate
from render import transitions

lib = means.Lib("lib/rv64.fi")
expr = meaning(lib, "rv64", "addi x10, x11, 13", -1, 4, 1)
assert equal(expr, ("add", "r", "13"))
assert not equal(expr, ("add", "r", "14"))
assert meaning(lib, "rv64", "addi x12, x11, 13", -1, 4, 1) is None
try:
    validate("rv64", "li x10, 2{}", [5])
except ValueError as error:
    assert str(error) == "li x10, 25"
else:
    raise AssertionError("accepted the wrong parameter")

assert transitions([(["4"], -1, "a"), (["6"], -1, r"a\0Ab"), (["add", "r", "2"], -1, "z")]) == {
    (4, 6): 2
}
data = """5
0 0 0
-1 4 1
-1 6 2
-2 0 3
2 2 4
1
4 6 4
5
2 4
2 6
2 4
2 97
2 97
1
2 6
"""
p = subprocess.run(["build/dag"], input=data, capture_output=True, text=True, check=True)
steps = p.stdout.splitlines()
assert steps[:6] == ["0 1 -1", "0 2 -1", "0 1 -1", "0 3 -1", "0 3 -1", "0 2 -1"]
assert steps[6:] == ["0 1 -1", "0 4 0", "0 -1 0", "0 3 -1", "0 -1 3", "0 2 -1"]
print("binding, frame, derivation, dominance and reuse passed")
