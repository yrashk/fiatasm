"""Frozen synthetic evaluation set. No discovery code imports this module."""

# Assignment order matters. Include cross-dependencies and nonlinear loops.
cases = [
    ("x=x+y", "z=z-v", "x^z"),
    ("z=z^y", "x=x+n", "z+x"),
    ("x=x-n", "z=z+y", "x-z"),
    ("x=x^v", "z=z^y", "z|x"),
    ("z=z+n", "x=x+y", "x&z"),
    ("x=x-y", "z=z-n", "z*x"),
    ("x=x+v", "x=x+n", "x"),
    ("z=z-n", "z=z+y", "z"),
    ("x=x^y", "x=x^v", "x"),
    ("x=x+y", "y=y+v", "x"),
    ("z=z-x", "x=x+n", "z+x"),
    ("x=x*y", "z=z+y", "x^z"),
    ("x=x+n", "x=x^v", "x"),
    ("z=z^x", "x=x+v", "x+z"),
    ("x=x+z", "z=z+x", "x"),
    ("z=z*n", "x=x^z", "z-x"),
]
straight = [
    ("t=x^y", "t+n"),
    ("t=v*z", "t-x"),
    ("t=y&z", "t|x"),
    ("t=x+v", "t^y"),
    ("t=z<<7", "t-x"),
    ("t=x>>3", "t+y"),
    ("t=v-n", "t*z"),
    ("t=y|x", "t&v"),
]


def corpus():
    for i in range(len(cases) + len(straight)):
        name = f"held{i}"
        code = [f"meaning {name}(x:u64,n:u64,y:u64,z:u64,v:u64)->u64"]
        c = [f"U ref_{name}(U x,U n,U y,U z,U v){{U t;"]
        if i < len(cases):
            a, b, expr = cases[i]
            mask = (15, 31, 63)[i % 3]
            code += [f"n=n&{mask}", "while n", a, b, "n=n-1", "end"]
            c.append(f"n&={mask};while(n){{{a};{b};--n;}}")
        else:
            a, expr = straight[i - len(cases)]
            code.append(a)
            c.append(a + ";")
        if len(expr) > 1:
            code.append("r=" + expr)
            expr_result = "r"
        else:
            expr_result = expr
        code += ["return " + expr_result, "end"]
        c.append("return " + expr + ";}")
        yield name, "\n".join(code) + "\n", "".join(c)
