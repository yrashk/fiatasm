"""Check group construction and paired timing validation without compiling SQLite."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlite_groups import SYMBOL, cohort, graph, labels, partition, report


def check(root):
    trace = root/"test.call"
    trace.write_text(f"""fn={SYMBOL}
0x1 0 99
cfn=a
calls=20 0x2 0
0x1 0 2
fn=a
0x2 0 2
cfn=b
calls=2 0x3 0
0x2 0 2
fn=b
0x3 0 2
fn=c
0x4 0 2
fn=d
0x5 0 2
""")
    text = "".join(f"define void @{name}() {{\n{body}\n}}\n"
                   for name, body in [(SYMBOL, ""), ("a", "call void @c()"),
                                      ("b", ""), ("c", ""), ("d", "")])
    weights, edges = graph(text, trace)
    assert weights == dict.fromkeys("abcd", 2)
    assert edges == {("a", "b"): 4, ("a", "c"): 1}
    for order in (weights, dict(reversed(weights.items()))):
        assert partition(order, edges, 2) == [["a", "b"], ["c", "d"]]
    (root/"counts.tsv").write_text("name\tdelta_copies64\tdelta_pushPop\n"
                                   "c\t1\t0\na\t3\t1\nb\t1\t3\n")
    assert cohort(root) == [["a", "b"], ["c"]]
    rows = [f"{j} {layout}-{name} {100 if name in ('f', 'c1', 'f1') else 50}\n"
            for j in (0, 1) for layout in ("fc", "cf") for name in labels(2)]
    path = root/"times.tsv"
    path.write_text("".join(rows))
    out = StringIO()
    with redirect_stdout(out):
        report(root, 2)
    assert "all 2.0 2.0 pooled 2.0" in out.getvalue()
    for bad in (rows[:-1], rows + rows[:1]):
        path.write_text("".join(bad))
        try:
            report(root, 2)
        except ValueError:
            continue
        raise AssertionError("invalid timing matrix accepted")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        check(Path(tmp))
    print("Call graph partitions, traffic cohort and timing matrices checked")
