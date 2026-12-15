//! Standalone meaning interpreter. See docs/FUNCTIONS.md.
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
    Call(usize, usize, Vec<usize>),
    Load(usize, usize, usize),
    Store(Value, usize, usize),
    Advance(usize),
    Map(u8),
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
type Unit<'a> = (&'a str, usize, Vec<Inst<'a>>, bool);
fn parse<'a>(src: &'a str, prev: &[Unit<'a>]) -> Option<Unit<'a>> {
    let mut label = None;
    let mut calls = false;
    let mut slots = 0;
    use Inst::*;
    if !src.is_ascii() || src.contains('\0') || src.len() > 65536 {
        return None;
    }
    let mut code = Vec::new();
    let mut buffer = false;
    let mut mapped = false;
    let mut available = 0;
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
            let ["meaning", id, "(", params @ .., ")", "->", result] = t.as_slice() else {
                return None;
            };
            if !name(id) || (!params.is_empty() && params.len() % 4 != 3) {
                return None;
            }
            label = Some(*id);
            mapped = *result == "bytes";
            if mapped && params.len() != 11 || !mapped && *result != "u64" {
                return None;
            }
            buffer = params.get(2) == Some(&"bytes");
            for part in params.chunks(4) {
                if !name(part[0])
                    || names.contains(&part[0])
                    || part[1..3]
                        != [
                            ":",
                            if (buffer && names.is_empty()) || (mapped && names.len() < 2) {
                                "bytes"
                            } else {
                                "u64"
                            },
                        ]
                    || (part.len() == 4 && part[3] != ",")
                {
                    return None;
                }
                names.push(part[0]);
            }
            if names.len() > 6 || (buffer && names.len() < 2) {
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
        if mapped {
            let body = if matches!(t.len(), 5 | 7) {
                t.strip_suffix(&["disjoint"])?
            } else {
                &t
            };
            let op = match body {
                ["map", d, "=", s] if *d == names[0] && *s == names[1] => b'=',
                ["map", d, "=", a, op, s]
                    if *d == names[0]
                        && d == a
                        && *s == names[1]
                        && matches!(*op, "^" | "&" | "|") =>
                {
                    op.as_bytes()[0]
                }
                _ => return None,
            };
            code.push(Map(op));
            returned = true;
            continue;
        }
        if t == ["end"] || t == ["else"] {
            available = 0;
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
        if buffer {
            if t.len() == 3 && h == "advance" && t[1] == names[0] {
                let k = number(t[2])?;
                if k == 0 || k > 32 || k > available {
                    return None;
                }
                available -= k;
                code.push(Advance(k as usize));
                continue;
            }
            let load = t.len() == 5 && t[1] == "=";
            let u = if load { &t[2..] } else { &t[..] };
            if (load || t.len() == 4) && u[1] == names[0] {
                let w = match (load, u[0]) {
                    (true, "load8") | (false, "store8") => 1,
                    (true, "load32") | (false, "store32") => 4,
                    (true, "load64") | (false, "store64") => 8,
                    _ => return None,
                };
                let off = number(u[2])?;
                if off > 24 || off % 8 != 0 || off + w > available {
                    return None;
                }
                if load {
                    if !name(h) || names[..2].contains(&h) {
                        return None;
                    }
                    let d = names.iter().position(|x| *x == h).unwrap_or_else(|| {
                        names.push(h);
                        names.len() - 1
                    });
                    if d >= 32 {
                        return None;
                    }
                    code.push(Load(d, off as usize, w as usize));
                } else {
                    if u[3] == names[0] {
                        return None;
                    }
                    code.push(Store(value(u[3])?, off as usize, w as usize));
                }
                continue;
            }
            if t.contains(&names[0]) || h == names[1] {
                return None;
            }
            if ctrl {
                available =
                    if t.len() == 4 && t[1] == names[1] && t[2] == ">=" && !names.contains(&t[3]) {
                        number(t[3])?
                    } else {
                        0
                    };
            }
        }
        if !ctrl && !buffer && expr.len() >= 4 && expr[0] == "call" {
            if !name(h) || t[1] != "=" || expr[2] != "(" || *expr.last()? != ")" {
                return None;
            }
            let target = prev.iter().position(|u| u.0 == expr[1])?;
            let n = prev[target].1;
            if expr.len() != 4 + (2 * n).saturating_sub(1) {
                return None;
            }
            let mut ids = Vec::new();
            for j in 0..n {
                if j > 0 && expr[2 + 2 * j] != "," {
                    return None;
                }
                ids.push(names.iter().position(|s| *s == expr[3 + 2 * j])?);
            }
            let d = names.iter().position(|s| *s == h).unwrap_or_else(|| {
                names.push(h);
                names.len() - 1
            });
            slots = slots.max(d + 1);
            calls = true;
            code.push(Call(d, target, ids));
            continue;
        }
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
            slots = slots.max(d + 1);
            code.push(Set(op, d, a, b))
        }
    }
    if !done || code.len() > 256 {
        return None;
    }
    if calls && slots > 12 {
        return None;
    }
    Some((label?, argc?, code, buffer))
}
fn parse_program(src: &str) -> Option<Vec<Unit<'_>>> {
    if src.len() > 65536 {
        return None;
    }
    let mut all = Vec::new();
    if let Some(body) = src.strip_prefix("module\n") {
        for text in body.split("\n---\n") {
            if all.len() == 16 {
                return None;
            }
            let u = parse(text, &all)?;
            if u.3 || all.iter().any(|v| v.0 == u.0) {
                return None;
            }
            all.push(u);
        }
    } else {
        all.push(parse(src, &[])?);
    }
    Some(all)
}

/// Check a standalone function or module without running it.
pub fn valid(src: &str) -> bool {
    parse_program(src).is_some()
}

/// Evaluate text with CLI argument spelling. Invalid input or exhausted fuel returns None.
pub fn run(src: &str, args: &[String]) -> Option<String> {
    use Inst::*;
    let all = parse_program(src)?;
    let &(_, argc, ref entry, buffer) = all.last()?;
    let mut code = entry;
    let mut frames = Vec::new();
    if argc != args.len() {
        return None;
    }
    if let [Map(op)] = code.as_slice() {
        use std::fmt::Write;
        let n = number(&args[2])?;
        if n > 32768 {
            return None;
        }
        let d = args[0].strip_prefix("0x")?;
        let s = args[1].strip_prefix("0x")?;
        for h in [d, s] {
            if h.len() != 2 * n as usize || !h.bytes().all(|b| b.is_ascii_hexdigit()) {
                return None;
            }
        }
        let mut out = String::from("0x");
        for j in (0..s.len()).step_by(2) {
            let a = u8::from_str_radix(&d[j..j + 2], 16).ok()?;
            let b = u8::from_str_radix(&s[j..j + 2], 16).ok()?;
            let v = match *op {
                b'^' => a ^ b,
                b'&' => a & b,
                b'|' => a | b,
                _ => b,
            };
            write!(out, "{v:02x}").ok()?;
        }
        return Some(out);
    }
    let mut r = [0u64; 33];
    let mut data = Vec::new();
    let mut pos = 0;
    if buffer {
        let hex = args[0].strip_prefix("0x")?;
        if hex.len() > 65536
            || hex.len() % 2 != 0
            || !hex.bytes().all(|x| x.is_ascii_hexdigit())
            || number(&args[1])? != (hex.len() / 2) as u64
        {
            return None;
        }
        for j in (0..hex.len()).step_by(2) {
            data.push(u8::from_str_radix(&hex[j..j + 2], 16).ok()?);
        }
    }
    for (i, s) in args.iter().enumerate().skip(buffer as usize) {
        r[i] = number(s)?;
    }
    let mut pc = 0;
    for _ in 0..100000 {
        let ins = code.get(pc)?;
        pc += 1;
        match *ins {
            Advance(k) => {
                pos += k;
                r[1] = r[1].checked_sub(k as u64)?;
            }
            Load(d, off, w) => {
                let mut tmp = [0u8; 8];
                tmp[..w].copy_from_slice(data.get(pos + off..pos + off + w)?);
                r[d] = u64::from_le_bytes(tmp);
            }
            Store(v, off, w) => data
                .get_mut(pos + off..pos + off + w)?
                .copy_from_slice(&v.get(&r).to_le_bytes()[..w]),
            Map(_) => return None,
            Call(d, target, ref ids) => {
                let mut next = [0; 33];
                for (k, &id) in ids.iter().enumerate() {
                    next[k] = r[id];
                }
                frames.push((code, r, pc, d));
                code = &all[target].2;
                r = next;
                pc = 0;
            }
            Return(v) => {
                let x = v.get(&r);
                if let Some((caller, saved, resume, d)) = frames.pop() {
                    code = caller;
                    r = saved;
                    pc = resume;
                    r[d] = x;
                } else {
                    return Some(x.to_string());
                }
            }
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
/// Run the --eval-meaning CLI on a path followed by arguments.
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
