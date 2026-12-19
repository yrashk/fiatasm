"""Check search ordering, proof acceptance, liveness and DP cost boundaries."""
import subprocess
import z3
from discover import symbolic, run
from lower import costs


def plan(rule, row):
    data = rule+"\n\n"+row+"\n"
    return subprocess.check_output(["build/cover"], input=data, text=True).split()


# An external tied input can require a copy. A private intermediate need not.
rule = "!8 1 add add r r r"
assert plan(rule, "add r r add @0 r") == ["-1","-1"]
assert plan(rule, "mul r r add @0 r add @1 r") == ["-1","-1","0"]
assert plan("!8 0 add add r r r", "add r r add @0 r") == ["-1","0"]
# Find a colliding literal and confirm full matching.
collision = next(i for i in range(2,100) if (i*0x9e3779b97f4a7c15>>60)&15 == 9)
assert plan("add r 1",f"add r {collision}") == ["-1"]
assert costs([([],0,""),([],1,"")],[(0,[0,1]),(1,[-1,0])]) == (11,1)

atoms = [["add","r","1"], ["sub","r","r"]]
args = z3.BitVecs("x y", 64)
expr = symbolic(["add","sub","r","r","1"], args)
for refs, expected in [([0,1], z3.unsat), ([1,0], z3.sat)]:
    s = z3.SolverFor("QF_BV")
    s.add(expr != run([(1,refs),(0,[-1])],atoms,args,symbolic))
    assert s.check() == expected
print("pressure, matching, collision and operand mutation tests passed")
