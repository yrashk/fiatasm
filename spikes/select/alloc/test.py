"""Exercise grammar selection independently of the ISA tools."""
import subprocess
from apply import encode, select
from mine import forests

source = """define i64 @f(i64 %0, i64 %1) {
  %3 = mul i64 %0, %1
  %4 = add i64 %3, %1
  %5 = shl i64 %4, 2
  %6 = sub i64 %5, %4
  ret i64 %6
}"""
nodes, = forests(source.splitlines())
assert encode(nodes) == "mul r r add @0 r shl r 2 sub @2 r"
keys = ["mul r r", "add mul r r r", "shl add mul r r r 2", "sub shl r 2 r"]
# %4 is shared. The third production must never swallow its definition.
data = "\n".join(keys) + "\n\n" + encode(nodes) + "\n"
output = subprocess.check_output(["build/cover"], input=data, text=True)
assert output.split() == ["0", "1", "-1", "3"]
rules = [(key.split(), -1, "") for key in keys]
assert list(select(nodes, map(int, output.split()), rules)) == [
    ("%6", ["%4", "%4"], -1, "", 2),
    ("%4", ["%0", "%1", "%1"], -1, "", 2)]
for bad in ["add r\n\n", "add r r\n\nadd @0 r", "add r r\n\nadd r r add @0 @0"]:
    assert subprocess.run(["build/cover"], input=bad, text=True, capture_output=True).returncode
print("shared definitions, nested cuts and malformed forests passed")
