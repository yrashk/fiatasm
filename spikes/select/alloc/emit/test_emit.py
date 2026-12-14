"""Regression checks for a destructive alternative and a missing byte."""
from differential import compare
from live import keyed, later_uses
from rank import ranking
from pathlib import Path
from tempfile import TemporaryDirectory
import means

lines = """define i64 @f(i64 %0) {
  %2 = shl i64 %0, 2
  %3 = xor i64 %2, %0
  ret i64 %3
}
define i64 @g(i64 %0) {
  %2 = shl i64 %0, 2
  ret i64 %2
}""".splitlines()
later = later_uses(lines)
assert keyed(("shl", "%0", "2", 1, True), later) == (50, 2)
assert keyed(("shl", "%0", "2", 6, True), later) == (20, 2)
try:
    compare([(0, 17, "01")], ["1 00"])
except ValueError:
    pass
else:
    raise AssertionError("wrong materializer byte accepted")

lib = means.Lib("lib/x64.fi")
stmt = "imul rax, rdi, 4"
with TemporaryDirectory() as d:
    p = Path(d) / "model"
    location = lib.find(stmt)[0].rule.where
    p.write_text(f"rule sample {location}\n  note @cost 3\nend\n")
    score = ranking(p)
    assert score(lib, stmt) == 3
    assert score(lib, "shl rax, 2") == float("inf")
print("copy estimate, function boundary, mismatch and unknown cost passed")
