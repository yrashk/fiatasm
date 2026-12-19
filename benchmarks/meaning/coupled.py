"""Frozen R19 evaluation corpus. Excluded from offline discovery."""

# Two orders, different signs, projected and combined results, alternate homes.
cases = [
    ("x=x+y", "y=y+z", "x"),
    ("y=y+z", "x=x+y", "x"),
    ("x=x-y", "y=y+v", "x^y"),
    ("y=y+v", "x=x-y", "x^y"),
    ("z=z+y", "y=y-v", "z-y"),
    ("y=y-v", "z=z+y", "z-y"),
    ("v=v-z", "z=z-x", "v+z"),
    ("z=z-x", "v=v-z", "v+z"),
    ("y=y+v", "v=v+z", "y|v"),
    ("v=v+z", "y=y+v", "y|v"),
    ("x=x+y", "y=y-z", "x"),
    ("y=y-z", "x=x+y", "x"),
    # Alias hazards, mixed operations, counter dependence and live counter.
    ("x=x+y", "y=y+x", "x"),
    ("y=y+z", "z=z-y", "y^z"),
    ("x=x^y", "y=y+v", "x"),
    ("y=y*z", "x=x+y", "x"),
    ("x=x-y", "y=y+n", "x+y"),
    ("x=x+y", "y=y+v", "x+n"),
    # Independent, repeated destination and straight-line controls.
    ("x=x-y", "v=v+n", "v^x"),
    ("y=y+z", "y=y-v", "y"),
    ("x=x*z", "y=y+v", "x^y"),
    ("x=x+v", "v=v^z", "x+v"),
    ("x=x+y", "y=y+z", "x^y"),
    ("z=z-v", "x=x*z", "x+y"),
]


def corpus():
    for i, (a, b, result) in enumerate(cases):
        name = f"chain{i}"
        code = [f"meaning {name}(x:u64,n:u64,y:u64,z:u64,v:u64)->u64"]
        c = [f"U ref_{name}(U x,U n,U y,U z,U v){{"]
        if i < 22:
            mask = (15, 31, 63)[(i // 2) % 3]
            code.extend([f"n=n&{mask}", "while n", a, b, "n=n-1", "end"])
            c.append(f"n&={mask};while(n){{{a};{b};--n;}}")
        else:
            code.extend([a, b])
            c.append(f"{a};{b};")
        code.extend(["return " + result, "end"])
        c.append("return " + result + ";}")
        yield name, "\n".join(code) + "\n", "".join(c)
