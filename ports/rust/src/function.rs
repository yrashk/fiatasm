// Standalone meaning interpreter. See docs/FUNCTIONS.md.
#[derive(Clone, Copy)]
enum Value {
    Reg(usize),
    Immediate(u64),
}
impl Value {
    fn get(self, r: &[u64]) -> u64 {
        match self {
            Self::Reg(i) => r[i],
            Self::Immediate(n) => n,
        }
    }
}
enum Inst<'a> {
    Set(&'a str, usize, Value, Value),
    Test(Value, usize),
    Jump(usize),
    Return(Value),
}
fn number(s: &str) -> Option<u64> {
    if s.len() > 63 {
        return None;
    }
    if let Some(h) = s.strip_prefix("0x") {
        if !h.bytes().all(|c| c.is_ascii_hexdigit()) {
            return None;
        }
        u64::from_str_radix(h, 16).ok()
    } else if s.bytes().all(|c| c.is_ascii_digit()) {
        s.parse().ok()
    } else {
        None
    }
}
fn name(s: &str) -> bool {
    !matches!(
        s,
        "if" | "else" | "while" | "end" | "return" | "meaning" | "u64"
    ) && s
        .as_bytes()
        .first()
        .is_some_and(|c| c.is_ascii_alphabetic() || *c == b'_')
        && s.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_')
}
fn tokens(mut s: &str) -> Option<Vec<&str>> {
    if s.len() > 1024 {
        return None;
    }
    let mut v = Vec::new();
    while !s.is_empty() {
        let c = s.as_bytes()[0];
        if c == b';' {
            break;
        }
        if matches!(c, b' ' | b'\t' | b'\r') {
            s = &s[1..];
            continue;
        }
        let n = if matches!(
            s.get(..2),
            Some("->" | "<<" | ">>" | "==" | "!=" | "<=" | ">=")
        ) {
            2
        } else {
            s.bytes()
                .take_while(|c| c.is_ascii_alphanumeric() || *c == b'_')
                .count()
                .max(1)
        };
        if n > 63 || v.len() == 32 {
            return None;
        }
        v.push(&s[..n]);
        s = &s[n..];
    }
    Some(v)
}
fn parse(src: &str) -> Option<(usize, Vec<Inst<'_>>)> {
    use Inst::*;
    if !src.is_ascii() || src.contains('\0') || src.len() > 65536 {
        return None;
    }
    let mut code = Vec::new();
    let mut names = Vec::new();
    let mut blocks = Vec::new();
    let (mut argc, mut done, mut returned) = (None, false, false);
    for line in src.split('\n') {
        let t = tokens(line)?;
        if t.is_empty() {
            continue;
        }
        if done {
            return None;
        }
        let h = t[0];
        if argc.is_none() {
            let ["meaning", id, "(", params @ .., ")", "->", "u64"] = t.as_slice() else {
                return None;
            };
            if !name(id) || (!params.is_empty() && params.len() % 4 != 3) {
                return None;
            }
            for part in params.chunks(4) {
                if !name(part[0])
                    || names.contains(&part[0])
                    || part[1..3] != [":", "u64"]
                    || (part.len() == 4 && part[3] != ",")
                {
                    return None;
                }
                names.push(part[0]);
            }
            if names.len() > 6 {
                return None;
            }
            argc = Some(names.len());
            continue;
        }
        if t == ["end"] && blocks.is_empty() {
            if !returned {
                return None;
            }
            done = true;
            continue;
        }
        if returned {
            return None;
        }
        if t == ["end"] || t == ["else"] {
            let (kind, start, patch, count) = blocks.pop()?;
            names.truncate(count);
            if h == "else" {
                if kind != "if" {
                    return None;
                }
                blocks.push((h, start, code.len(), count));
                code.push(Jump(0));
            } else if kind == "while" {
                code.push(Jump(start))
            }
            let dest = code.len();
            match code.get_mut(patch)? {
                Test(_, d) | Jump(d) => *d = dest,
                _ => return None,
            }
            continue;
        }
        let ctrl = matches!(h, "if" | "while" | "return");
        let expr = t.get(if ctrl { 1 } else { 2 }..)?;
        let value = |x: &str| {
            names
                .iter()
                .position(|n| *n == x)
                .map(Value::Reg)
                .or_else(|| number(x).map(Value::Immediate))
        };
        let mut a = value(expr.first()?)?;
        let (op, b) = match expr {
            [_] => ("copy", Value::Immediate(0)),
            [_, op @ ("+" | "-" | "*" | "&" | "|" | "^" | "/" | "%" | "<<" | ">>" | "==" | "!="
            | "<" | "<=" | ">" | ">="), y] => (*op, value(y)?),
            _ => return None,
        };
        if matches!(op, "<<" | ">>") && matches!(b, Value::Reg(_)) {
            return None;
        }
        let start = code.len();
        if ctrl {
            if op != "copy" {
                code.push(Set(op, 32, a, b));
                a = Value::Reg(32);
            }
            if h == "return" {
                returned = blocks.is_empty();
                code.push(Return(a))
            } else {
                if blocks.len() == 32 {
                    return None;
                }
                blocks.push((h, start, code.len(), names.len()));
                code.push(Test(a, 0))
            }
        } else {
            if !name(h) || t[1] != "=" {
                return None;
            }
            let d = names.iter().position(|n| *n == h).unwrap_or_else(|| {
                names.push(h);
                names.len() - 1
            });
            if d >= 32 {
                return None;
            }
            code.push(Set(op, d, a, b))
        }
    }
    if !done || code.len() > 256 {
        return None;
    }
    Some((argc?, code))
}
pub fn run(src: &str, args: &[String]) -> Option<u64> {
    use Inst::*;
    let (argc, code) = parse(src)?;
    if argc != args.len() {
        return None;
    }
    let mut r = [0u64; 33];
    for (i, s) in args.iter().enumerate() {
        r[i] = number(s)?;
    }
    let mut pc = 0;
    for _ in 0..100000 {
        let ins = code.get(pc)?;
        pc += 1;
        match *ins {
            Return(v) => return Some(v.get(&r)),
            Jump(d) => pc = d,
            Test(v, d) => {
                if v.get(&r) == 0 {
                    pc = d
                }
            }
            Set(op, d, x, y) => {
                let (a, b) = (x.get(&r), y.get(&r));
                r[d] = match op {
                    "copy" => a,
                    "+" => a.wrapping_add(b),
                    "-" => a.wrapping_sub(b),
                    "*" => a.wrapping_mul(b),
                    "&" => a & b,
                    "|" => a | b,
                    "^" => a ^ b,
                    "/" => a.checked_div(b).unwrap_or(u64::MAX),
                    "%" => a.checked_rem(b).unwrap_or(a),
                    "<<" => {
                        if b >= 64 {
                            0
                        } else {
                            a << b
                        }
                    }
                    ">>" => {
                        if b >= 64 {
                            0
                        } else {
                            a >> b
                        }
                    }
                    "==" => (a == b) as u64,
                    "!=" => (a != b) as u64,
                    "<" => (a < b) as u64,
                    "<=" => (a <= b) as u64,
                    ">" => (a > b) as u64,
                    ">=" => (a >= b) as u64,
                    _ => return None,
                }
            }
        }
    }
    None
}
pub fn main(args: &[String]) -> i32 {
    if let Some(v) = args
        .first()
        .and_then(|p| std::fs::read_to_string(p).ok())
        .and_then(|s| run(&s, &args[1..]))
    {
        println!("{v}");
        0
    } else {
        eprintln!("invalid meaning program, arguments or execution limit");
        1
    }
}
