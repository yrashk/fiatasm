//! Rule database (docs/RULEDB.md): a library's model plus the encoding forms learned from its
//! rules, mirroring `ports/python/fiat/ruledb.py` (the reference; its text is the oracle).
//!
//! Layer: port L3, over the engine (L2), the model dump (L1) and the query trace. A form is
//! one way a rule encodes: the rules and arms that ran (its path), the bytes of a base
//! statement, and per operand the bits it moves when one bit of the operand flips (columns).
//! Everything is learned by assembling probes: LIB.fi's text with `org AT` and one statement
//! appended as new last lines, each its own build, so no probe sees another's ghosts or errors.
//!
//! Invariants: the output is a function of LIB.fi alone, never of FIAT_JOBS, thread timing,
//! hash order or addresses. Probes are pure, so their answers are memoised by text; batches
//! are spread over FIAT_JOBS threads (default: the CPU count) and answers land by index.
//! Registers are sorted by value (unsigned), then name (bytewise); operands are learned in
//! pattern order, bits from 0 up; forms of a generation are added in (parent form, probe)
//! order, the first seed of each path winning, at most `MAX_FORMS` per rule.

use crate::error::{Error, Result};
use crate::ids::{Id, NodeId, RuleId};
use crate::model::{render, rule_id, shape_key, toks};
use crate::query::{walk, Step, Trace};
use crate::token::{Tok, Where};
use crate::world::{read_file, NodeKind, Pat, Reader, Val, World};
use crate::{parse_program, settle_program};
use std::collections::{BTreeMap, HashMap};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

const VERSION: &[u8] = b"fiat-ruledb 2";
/// Where probes sit; the second tells pc-relative forms.
const AT: i64 = 0x10000;
const AT2: i64 = 0x11000;
/// Where relative forms are checked again: not page aligned.
const AT3: i64 = 0x12344;
/// Number operands at base: the first the library accepts.
const SEEDS: [i64; 5] = [0, 1, 2, 4, 8];
/// Forms learned per rule.
const MAX_FORMS: usize = 32;
/// Bits of a number operand probed per step.
const BITS: u32 = 8;

/// A 64-bit value as a Fiat number: hex, negative with a minus (2^63 stays positive).
fn num(v: i64) -> Vec<u8> {
    let u = v as u64;
    if u >> 63 == 1 && u != 1 << 63 {
        format!("-0x{:x}", u.wrapping_neg()).into_bytes()
    } else {
        format!("0x{:x}", u).into_bytes()
    }
}

fn hexb(b: &[u8]) -> Vec<u8> {
    if b.is_empty() {
        return b"-".to_vec();
    }
    b.iter().flat_map(|x| format!("{:02x}", x).into_bytes()).collect()
}

fn xor(a: &[u8], b: &[u8]) -> Vec<u8> {
    a.iter().zip(b).map(|(x, y)| x ^ y).collect()
}

fn latin1(b: &[u8]) -> String {
    b.iter().map(|&c| c as char).collect()
}

/// A rule's place, comparable across builds: each probe parses afresh, so rules match by place.
type Place = (Option<Vec<u8>>, i64);

fn place_of(at: &Where) -> Place {
    (at.file.as_deref().map(<[u8]>::to_vec), at.line)
}

/// What one probe built: its bytes, the library rule at the root of its path (if the root is
/// a rule of the library) and the path's text (`RULE-ID ARM / shape SHAPE-ID / ...`).
struct Got {
    bytes: Vec<u8>,
    root: Option<usize>,
    sig: String,
}

type Answer = Option<Arc<Got>>;

/// What every probe needs, shared by the worker threads (no `World`: worlds are per build).
struct Shared {
    path: Vec<u8>,
    text: Vec<u8>,
    /// The statement's line: one past the `org` line.
    line: i64,
    /// Library rules by place (the last rule at a place wins) and their identities.
    at: HashMap<Place, usize>,
    ids: Vec<String>,
}

impl Shared {
    /// Assemble `stmt` alone after the library at `org`: None when the build has diagnostics
    /// or no top-level statement at the probe's line.
    fn one(&self, stmt: &[u8], org: i64) -> Answer {
        let mut text = self.text.clone();
        text.extend_from_slice(b"org ");
        text.extend_from_slice(&num(org));
        text.push(b'\n');
        text.extend_from_slice(stmt);
        text.push(b'\n');
        let own = self.path.clone();
        let read: Reader = Box::new(move |p: &[u8]| if p == own { Some(text.clone()) } else { read_file(p) });
        let (mut w, top, _, last) = parse_program(&self.path, Vec::new(), Vec::new(), Some(read)).ok()?;
        w.trace = Some(Box::default());
        let image = settle_program(&mut w, &top, last).ok()?;
        let tr = w.trace.take()?;
        let f = tr.roots.iter().copied().find(|&f| {
            tr.frames[f].place.as_ref().is_some_and(|p| p.line == self.line && p.file.as_deref() == Some(&self.path[..]))
        })?;
        let (mut root, mut sig) = (None, Vec::new());
        self.path_of(&w, &tr, f, &mut root, &mut sig);
        let fr = &tr.frames[f];
        Some(Arc::new(Got { bytes: image[fr.out0..fr.out1].to_vec(), root, sig: sig.join(" / ") }))
    }

    /// The frames of a probe in preorder: `RULE-ID ARM` or `shape SHAPE-ID`; `root` is set by
    /// the first frame when it is a library rule.
    fn path_of(&self, w: &World, tr: &Trace, f: usize, root: &mut Option<usize>, out: &mut Vec<String>) {
        let fr = &tr.frames[f];
        match (&fr.step, fr.rule) {
            (Step::Shape(s, _), _) => out.push(format!("shape {}", latin1(&shape_key(w, *s)))),
            (Step::Stmt(_), Some((r, arm))) => {
                let mine = self.at.get(&place_of(&w.rules[r].at)).copied();
                if out.is_empty() {
                    *root = mine;
                }
                let id = match mine {
                    Some(i) => self.ids[i].clone(),
                    None => rule_id(w, r),
                };
                out.push(format!("{} {}", id, arm));
            }
            (Step::Stmt(_), None) => {}
        }
        for &k in &fr.kids {
            self.path_of(w, tr, k, root, out);
        }
    }
}

/// The library run alone: its world, register classes, learnable rules and a probe runner.
struct Lib {
    w: World,
    top: Vec<NodeId>,
    over: Vec<NodeId>,
    /// Register classes by name (bytewise order): (value, name), by value then name.
    classes: BTreeMap<Vec<u8>, Vec<(i64, Vec<u8>)>>,
    /// Live rules in model order.
    rules: Vec<RuleId>,
    shared: Arc<Shared>,
    memo: HashMap<(Vec<u8>, i64), Answer>,
    jobs: usize,
}

impl Lib {
    fn new(path: &[u8]) -> Result<Lib> {
        let Some(mut text) = read_file(path) else {
            return Err(Error::fatal(&Where::default(), format!("cannot read {}", String::from_utf8_lossy(path))));
        };
        if text.last().is_some_and(|&c| c != b'\n') {
            text.push(b'\n');
        }
        let first = text.iter().filter(|&&c| c == b'\n').count() as i64 + 1;
        let (mut w, top, over, last) = parse_program(path, Vec::new(), Vec::new(), None)?;
        settle_program(&mut w, &top, last)?;
        let mut classes: BTreeMap<Vec<u8>, Vec<(i64, Vec<u8>)>> = BTreeMap::new();
        for s in w.syms.iter() {
            if let Val::Int(i) = &s.val {
                if let (Some(c), false) = (i.cls, i.pos) {
                    classes.entry(w.name_of(c).to_vec()).or_default().push((i.v, s.name.clone()));
                }
            }
        }
        for c in classes.values_mut() {
            c.sort_by(|a, b| (a.0 as u64, &a.1).cmp(&(b.0 as u64, &b.1)));
        }
        let mut live = vec![false; w.rules.len()];
        for (h, _) in w.syms.enumerate() {
            let mut r = w.first(h);
            while let Some(x) = r {
                live[x.index()] = true;
                r = w.below(x, h);
            }
        }
        let mut ns = Vec::new();
        walk(&w, &top, &mut ns);
        walk(&w, &over, &mut ns);
        let rules: Vec<RuleId> = ns
            .into_iter()
            .filter_map(|n| match w.nodes[n].kind {
                NodeKind::Rule(r) if live[r.index()] => Some(r),
                _ => None,
            })
            .collect();
        let mut at = HashMap::new();
        for (i, &r) in rules.iter().enumerate() {
            at.insert(place_of(&w.rules[r].at), i);
        }
        let ids = rules.iter().map(|&r| rule_id(&w, r)).collect();
        let shared = Arc::new(Shared { path: path.to_vec(), text, line: first + 1, at, ids });
        let jobs = std::env::var("FIAT_JOBS")
            .ok()
            .and_then(|j| j.parse().ok())
            .filter(|&j: &usize| j > 0)
            .unwrap_or_else(|| std::thread::available_parallelism().map_or(1, |n| n.get()));
        Ok(Lib { w, top, over, classes, rules, shared, memo: HashMap::new(), jobs })
    }

    /// Answer each (statement, org) as its own build, in order. New probes are spread over
    /// `jobs` threads; the answers do not depend on how.
    fn run(&mut self, probes: &[(Vec<u8>, i64)]) -> Vec<Answer> {
        let mut todo: Vec<(Vec<u8>, i64)> = Vec::new();
        let mut queued: HashMap<&(Vec<u8>, i64), ()> = HashMap::new();
        for p in probes {
            if !self.memo.contains_key(p) && queued.insert(p, ()).is_none() {
                todo.push(p.clone());
            }
        }
        let slots: Vec<Mutex<Answer>> = todo.iter().map(|_| Mutex::new(None)).collect();
        let next = AtomicUsize::new(0);
        let jobs = self.jobs.min(todo.len()).max(1);
        let sh = &self.shared;
        let work = || loop {
            let i = next.fetch_add(1, Ordering::Relaxed);
            if i >= todo.len() {
                break;
            }
            let a = sh.one(&todo[i].0, todo[i].1);
            *slots[i].lock().expect("probe slot") = a;
        };
        if jobs == 1 {
            work();
        } else {
            std::thread::scope(|s| {
                let hs: Vec<_> = (0..jobs)
                    .map(|_| std::thread::Builder::new().stack_size(1 << 29).spawn_scoped(s, work).expect("spawn a prober"))
                    .collect();
                for h in hs {
                    h.join().expect("a prober panicked");
                }
            });
        }
        for (p, a) in todo.into_iter().zip(slots) {
            self.memo.insert(p, a.into_inner().expect("probe slot"));
        }
        probes.iter().map(|p| self.memo[p].clone()).collect()
    }

    fn rid(&self, r: usize) -> &str {
        &self.shared.ids[r]
    }

    /// The first register of class `cls` with value `v`.
    fn reg(&self, cls: &[u8], v: i64) -> &[u8] {
        &self.classes[cls].iter().find(|x| x.0 == v).expect("a register of the class").1
    }

    fn order(&self, cls: &[u8], n: &[u8]) -> usize {
        self.classes[cls].iter().position(|x| x.1 == n).expect("a register of the class")
    }
}

/// One operand of a rule's pattern: a register of class `cls`, or a number.
struct OpSpec {
    name: Vec<u8>,
    pos: usize,
    cls: Option<Vec<u8>>,
}

type Cols = BTreeMap<u32, Vec<u8>>;

/// A learnable rule: its index, operands and the operand values of each seed.
type Todo = (usize, Arc<Vec<OpSpec>>, Vec<Vec<i64>>);

struct Form {
    rule: usize,
    k: usize,
    sig: String,
    base: Vec<i64>,
    bytes: Vec<u8>,
    pc: bool,
    cols: Vec<Cols>,
    regs: Vec<Vec<Vec<u8>>>,
    neg: Vec<Option<i64>>,
    sign: Vec<Option<Vec<u8>>>,
    linear: bool,
    ops: Arc<Vec<OpSpec>>,
    /// The relative operand (usize::MAX none), its bias K and base offset: base - (AT + K).
    rel: usize,
    bias: i64,
    off: i64,
}

impl Form {
    /// Operand j's base in the space it is learned in: the offset for the relative operand.
    fn b0(&self, j: usize) -> i64 {
        if j == self.rel { self.off } else { self.base[j] }
    }
    /// The value operand j takes for x in its learned space, in a statement at `at`.
    fn at_val(&self, j: usize, x: i64, at: i64) -> i64 {
        if j == self.rel { at.wrapping_add(self.bias).wrapping_add(x) } else { x }
    }
}

#[derive(Clone, Copy, PartialEq)]
enum Kind {
    Pc,
    Shift,
    Reg,
    Bit,
    Neg,
}

/// One planned probe of a form: what it changes (operand `j`, register value or bit) and
/// the operand values it assembles.
struct Plan {
    kind: Kind,
    j: usize,
    x: i64,
    vals: Vec<i64>,
    at: i64,
}

/// A probe that kept the form's path: (kind, operand, register value or bit, bytes).
type Hit = (Kind, usize, i64, Vec<u8>);

/// A seed of the next generation: ((parent, probe sequence), rule, operands, values, answer).
type Seed = ((usize, usize), usize, Arc<Vec<OpSpec>>, Vec<i64>, Arc<Got>);

enum Phase {
    Steps,
    Rebase,
    Full(Vec<u8>),
    Done,
}

/// A form's probes step by step (ruledb.py's `steps` generator as a state machine).
struct Stepper {
    f: usize,
    n: usize,
    seq: usize,
    hits: Vec<Hit>,
    bit_lo: BTreeMap<usize, u32>,
    neg_lo: BTreeMap<usize, u32>,
    seen: BTreeMap<usize, bool>,
    plan: Vec<Plan>,
    first: bool,
    phase: Phase,
    /// The first operand whose moved base kept the bytes and path.
    moved: Option<usize>,
    /// The base and bytes as found.
    obase: Vec<i64>,
    obytes: Vec<u8>,
}

/// The bias to try after k for a form of nb bytes, or none (biases() in the reference): 0, nb, then
/// 1 .. nb-1 by their lowest set bit, highest first (4, 2, 6, 1, 3, 5, 7 for 8 bytes).
fn next_bias(k: i64, nb: i64) -> Option<i64> {
    if k == 0 {
        return (nb != 0).then_some(nb);
    }
    let mut after = k == nb;
    let mut low = 1;
    while low * 2 < nb {
        low *= 2;
    }
    while low != 0 {
        // the values whose lowest set bit is low
        for c in (low..nb).step_by(2 * low as usize) {
            if after {
                return Some(c);
            }
            after |= c == k;
        }
        low >>= 1;
    }
    None
}

fn put(base: &[i64], j: usize, v: i64) -> Vec<i64> {
    let mut x = base.to_vec();
    x[j] = v;
    x
}

fn mask(cols: &Cols) -> u64 {
    cols.keys().fold(0, |m, &i| m | 1 << i)
}

/// Base bytes with the columns of the set bits of d; None when a bit has no column.
fn pred(bytes: &[u8], cols: &Cols, d: u64) -> Option<Vec<u8>> {
    let mut out = bytes.to_vec();
    for i in 0..64 {
        if d >> i & 1 == 1 {
            out = xor(&out, cols.get(&i)?);
        }
    }
    Some(out)
}

struct Learner {
    lib: Lib,
    forms: Vec<Form>,
    /// Paths known per rule.
    known: HashMap<usize, Vec<String>>,
}

impl Learner {
    /// The operands of rule `r`, or None when it cannot be learned (a gap, or a class without registers).
    fn ops(&self, r: RuleId) -> Option<Vec<OpSpec>> {
        let w = &self.lib.w;
        let mut o = Vec::new();
        for (i, p) in w.rules[r].pat.iter().enumerate() {
            let Pat::Cap { name, cls } = p else { continue };
            if w.many(*name) {
                return None;
            }
            let c = cls.map(|k| w.name_of(k).to_vec());
            if c.as_ref().is_some_and(|c| !self.lib.classes.contains_key(c)) {
                return None;
            }
            o.push(OpSpec { name: w.name_of(*name).to_vec(), pos: i, cls: c });
        }
        Some(o)
    }

    /// The statement rule `r` matches with operand values `vals`: registers by name, numbers as numbers.
    fn text(&self, r: usize, ops: &[OpSpec], vals: &[i64]) -> Vec<u8> {
        let w = &self.lib.w;
        let mut out: Vec<Vec<u8>> = Vec::new();
        for (i, p) in w.rules[self.lib.rules[r]].pat.iter().enumerate() {
            if let Some(j) = ops.iter().position(|o| o.pos == i) {
                out.push(match &ops[j].cls {
                    Some(c) => self.lib.reg(c, vals[j]).to_vec(),
                    None => num(vals[j]),
                });
            } else if let Pat::Lit(t) = p {
                out.push(match t {
                    Tok::Id(s, _) => w.name_of(*s).to_vec(),
                    t => toks(w, std::slice::from_ref(t)),
                });
            }
        }
        out.join(&b' ')
    }

    fn add(&mut self, r: usize, ops: Arc<Vec<OpSpec>>, v: Vec<i64>, got: &Got, gen: &mut Vec<usize>) {
        let forms = self.known.entry(r).or_default();
        if forms.contains(&got.sig) || forms.len() >= MAX_FORMS {
            return;
        }
        let k = forms.len();
        forms.push(got.sig.clone());
        self.forms.push(Form {
            rule: r,
            k,
            sig: got.sig.clone(),
            base: v,
            bytes: got.bytes.clone(),
            pc: false,
            cols: Vec::new(),
            regs: Vec::new(),
            neg: Vec::new(),
            sign: Vec::new(),
            linear: true,
            ops,
            rel: usize::MAX,
            bias: 0,
            off: 0,
        });
        gen.push(self.forms.len() - 1);
    }

    fn learn(&mut self) {
        let mut todo: Vec<Todo> = Vec::new();
        for r in 0..self.lib.rules.len() {
            let Some(ops) = self.ops(self.lib.rules[r]) else { continue };
            let seeds = SEEDS
                .iter()
                .map(|&s| ops.iter().map(|o| o.cls.as_ref().map_or(s, |c| self.lib.classes[c][0].0)).collect())
                .collect();
            todo.push((r, Arc::new(ops), seeds));
        }
        let probes: Vec<(Vec<u8>, i64)> =
            todo.iter().flat_map(|(r, ops, seeds)| seeds.iter().map(|v| (self.text(*r, ops, v), AT))).collect();
        let res = self.lib.run(&probes);
        let mut gen = Vec::new();
        let mut i = 0;
        for (r, ops, seeds) in &todo {
            for (k, v) in seeds.iter().enumerate() {
                if let Some(got) = &res[i + k] {
                    if got.root == Some(*r) {
                        self.add(*r, ops.clone(), v.clone(), got, &mut gen);
                        break;
                    }
                }
            }
            i += seeds.len();
        }
        while !gen.is_empty() {
            let mut seeds_of: Vec<Seed> = Vec::new();
            let mut steps: Vec<Stepper> = gen.iter().enumerate().map(|(n, &f)| self.start(f, n)).collect();
            let mut asks: Vec<Vec<(Vec<u8>, i64)>> = steps.iter_mut().map(|s| self.ask(s)).collect();
            while !steps.is_empty() {
                let all: Vec<(Vec<u8>, i64)> = asks.iter().flatten().cloned().collect();
                let res = self.lib.run(&all);
                let (mut k, mut nsteps, mut nasks) = (0, Vec::new(), Vec::new());
                for (mut s, a) in steps.into_iter().zip(asks) {
                    let part = &res[k..k + a.len()];
                    k += a.len();
                    if self.answer(&mut s, part, &mut seeds_of) {
                        nasks.push(self.ask(&mut s));
                        nsteps.push(s);
                    }
                }
                steps = nsteps;
                asks = nasks;
            }
            seeds_of.sort_by_key(|s| s.0);
            gen = Vec::new();
            for (_, r, ops, v, got) in seeds_of {
                self.add(r, ops, v, &got, &mut gen);
            }
        }
        self.forms.sort_by_key(|f| (f.rule, f.k));
    }

    /// Step 1's plan: the base at AT2, the moved bases (each number operand plus AT2 - AT, at AT2),
    /// then learning from scratch.
    fn start(&self, fi: usize, n: usize) -> Stepper {
        let f = &self.forms[fi];
        let mut plan = vec![Plan { kind: Kind::Pc, j: usize::MAX, x: 0, vals: f.base.clone(), at: AT2 }];
        for (j, o) in f.ops.iter().enumerate() {
            if o.cls.is_none() {
                plan.push(Plan { kind: Kind::Shift, j, x: 0, vals: put(&f.base, j, f.base[j].wrapping_add(AT2 - AT)), at: AT2 });
            }
        }
        let mut s = Stepper {
            f: fi,
            n,
            seq: 0,
            hits: Vec::new(),
            bit_lo: BTreeMap::new(),
            neg_lo: BTreeMap::new(),
            seen: BTreeMap::new(),
            plan,
            first: true,
            phase: Phase::Steps,
            moved: None,
            obase: f.base.clone(),
            obytes: f.bytes.clone(),
        };
        self.restart(&mut s);
        s
    }

    /// Learning from scratch: no hits, every window at bit 0, and every other register of each register operand.
    fn restart(&self, s: &mut Stepper) {
        let f = &self.forms[s.f];
        s.hits.clear();
        s.bit_lo.clear();
        s.seen.clear();
        for (j, o) in f.ops.iter().enumerate() {
            match &o.cls {
                Some(c) => {
                    for &(v, _) in &self.lib.classes[c] {
                        if v != f.base[j] {
                            s.plan.push(Plan { kind: Kind::Reg, j, x: v, vals: put(&f.base, j, v), at: AT });
                        }
                    }
                }
                None => {
                    s.bit_lo.insert(j, 0);
                    s.seen.insert(j, false);
                }
            }
        }
        s.neg_lo = s.bit_lo.clone();
        s.phase = Phase::Steps;
    }

    /// The first moved operand made relative with bias k, from the base as found: probe its base offset 0.
    fn relearn(&mut self, s: &mut Stepper, k: i64) {
        let f = &mut self.forms[s.f];
        f.base = s.obase.clone();
        f.bytes = s.obytes.clone();
        f.rel = s.moved.expect("a moved operand");
        f.bias = k;
        f.cols.clear();
        f.regs.clear();
        f.neg.clear();
        f.sign.clear();
        s.plan.push(Plan { kind: Kind::Pc, j: f.rel, x: 0, vals: put(&f.base, f.rel, AT.wrapping_add(k)), at: AT });
        s.phase = Phase::Rebase;
    }

    /// The probes of a stepper's current step: the next bit and negative windows join its plan.
    fn ask(&self, s: &mut Stepper) -> Vec<(Vec<u8>, i64)> {
        let f = &self.forms[s.f];
        match &s.phase {
            Phase::Steps => {
                for (&j, &lo) in &s.bit_lo {
                    for b in lo..(lo + BITS).min(64) {
                        let v = f.at_val(j, f.b0(j) ^ (1u64 << b) as i64, AT);
                        s.plan.push(Plan { kind: Kind::Bit, j, x: b as i64, vals: put(&f.base, j, v), at: AT });
                    }
                }
                for (&j, &lo) in &s.neg_lo {
                    for b in lo..(lo + BITS).min(64) {
                        let v = f.at_val(j, (1u64 << b).wrapping_neg() as i64, AT);
                        s.plan.push(Plan { kind: Kind::Neg, j, x: b as i64, vals: put(&f.base, j, v), at: AT });
                    }
                }
                s.plan.iter().map(|p| (self.text(f.rule, &f.ops, &p.vals), p.at)).collect()
            }
            Phase::Rebase => s.plan.iter().map(|p| (self.text(f.rule, &f.ops, &p.vals), p.at)).collect(),
            Phase::Full(_) => {
                let (v, _) = self.full(f);
                let mut out = vec![(self.text(f.rule, &f.ops, &v), AT)];
                if f.rel != usize::MAX {
                    let j = f.rel;
                    let x = f.at_val(j, f.b0(j) ^ mask(&f.cols[j]) as i64, AT3);
                    out.push((self.text(f.rule, &f.ops, &put(&v, j, x)), AT3));
                } else {
                    out.push((self.text(f.rule, &f.ops, &v), !AT));
                }
                out
            }
            Phase::Done => Vec::new(),
        }
    }

    /// Take a step's answers; true while the stepper has more to ask.
    fn answer(&mut self, s: &mut Stepper, res: &[Answer], seeds_of: &mut Vec<Seed>) -> bool {
        if let Phase::Full(want) = &s.phase {
            let f = &mut self.forms[s.f];
            f.linear = res.iter().all(|g| g.as_ref().is_some_and(|g| g.bytes == *want && g.sig == f.sig));
            let mut seen = vec![0u8; f.bytes.len()];
            for column in f.cols.iter().flat_map(|cols| cols.values()) {
                for (used, bits) in seen.iter_mut().zip(column) {
                    if *used & *bits != 0 {
                        f.linear = false;
                    }
                    *used |= *bits;
                }
            }
            let k = if f.linear || f.rel == usize::MAX { None } else { next_bias(f.bias, f.bytes.len() as i64) };
            let Some(k) = k else {
                s.phase = Phase::Done;
                return false;
            };
            self.relearn(s, k);
            return true;
        }
        if let Phase::Rebase = s.phase {
            {
                let f = &mut self.forms[s.f];
                if let Some(g) = res[0].as_ref().filter(|g| g.bytes.len() == f.bytes.len() && g.sig == f.sig) {
                    f.base[f.rel] = AT.wrapping_add(f.bias);
                    f.bytes = g.bytes.clone();
                }
                f.off = f.base[f.rel].wrapping_sub(AT).wrapping_sub(f.bias);
            }
            s.plan.clear();
            self.restart(s);
            return true;
        }
        let mut win: BTreeMap<(u8, usize), Vec<(i64, bool)>> = BTreeMap::new();
        {
            let f = &mut self.forms[s.f];
            for (p, got) in s.plan.iter().zip(res) {
                let key = (s.n, s.seq);
                s.seq += 1;
                if p.kind == Kind::Pc {
                    f.pc = !got.as_ref().is_some_and(|g| g.bytes == f.bytes && g.sig == f.sig);
                    continue;
                }
                if p.kind == Kind::Shift {
                    if s.moved.is_none() && got.as_ref().is_some_and(|g| g.bytes == f.bytes && g.sig == f.sig) {
                        s.moved = Some(p.j);
                    }
                    continue;
                }
                let ok = got.as_ref().filter(|g| g.root == Some(f.rule));
                let same = ok.is_some_and(|g| g.bytes.len() == f.bytes.len() && g.sig == f.sig);
                if same {
                    s.hits.push((p.kind, p.j, p.x, ok.expect("kept").bytes.clone()));
                } else if let Some(g) = ok {
                    seeds_of.push((key, f.rule, f.ops.clone(), p.vals.clone(), g.clone()));
                }
                win.entry((p.kind as u8, p.j)).or_default().push((p.x, same));
            }
        }
        s.plan.clear();
        if s.first && self.forms[s.f].pc {
            s.first = false;
            if s.moved.is_none() {
                s.phase = Phase::Done;
                return false;
            }
            self.relearn(s, 0);
            return true;
        }
        s.first = false;
        let none = Vec::new();
        for j in s.bit_lo.keys().copied().collect::<Vec<_>>() {
            let w = win.get(&(Kind::Bit as u8, j)).unwrap_or(&none);
            let any = w.iter().any(|&(_, x)| x);
            if any {
                s.seen.insert(j, true);
            }
            if (s.seen[&j] && !any) || s.bit_lo[&j] + BITS >= 64 {
                s.bit_lo.remove(&j);
            } else {
                *s.bit_lo.get_mut(&j).expect("window") += BITS;
            }
        }
        for j in s.neg_lo.keys().copied().collect::<Vec<_>>() {
            // a negative window counts from the lowest bit that kept the path (0 while none has)
            let low = s.hits.iter().filter(|h| h.0 == Kind::Bit && h.1 == j).map(|h| h.2).min().unwrap_or(0);
            let w = win.get(&(Kind::Neg as u8, j)).unwrap_or(&none);
            if !w.iter().all(|&(b, x)| b < low || x) || s.neg_lo[&j] + BITS >= 64 {
                s.neg_lo.remove(&j);
            } else {
                *s.neg_lo.get_mut(&j).expect("window") += BITS;
            }
        }
        if !s.bit_lo.is_empty() || !s.neg_lo.is_empty() {
            return true;
        }
        self.fit(s.f, &s.hits);
        let (_, want) = self.full(&self.forms[s.f]);
        s.phase = Phase::Full(want);
        true
    }

    /// Columns, registers and negative ranges of a form from the probes that kept its path.
    fn fit(&mut self, fi: usize, hits: &[Hit]) {
        let lib = &self.lib;
        let f = &self.forms[fi];
        let (mut cols_all, mut regs_all, mut neg_all, mut sign_all) = (Vec::new(), Vec::new(), Vec::new(), Vec::new());
        for (j, o) in f.ops.iter().enumerate() {
            let mine: Vec<&Hit> = hits.iter().filter(|h| h.1 == j).collect();
            let mut cols = Cols::new();
            let base = f.base[j];
            if let Some(c) = &o.cls {
                for h in &mine {
                    let d = (h.2 ^ base) as u64;
                    if d & d.wrapping_sub(1) == 0 {
                        let i = 63 - d.leading_zeros();
                        cols.entry(i).or_insert_with(|| xor(&h.3, &f.bytes));
                    }
                }
                let mut ok = vec![lib.reg(c, base).to_vec()];
                for h in &mine {
                    if pred(&f.bytes, &cols, (h.2 ^ base) as u64).as_deref() == Some(&h.3[..]) {
                        ok.push(lib.reg(c, h.2).to_vec());
                    }
                }
                ok.sort_by_key(|x| lib.order(c, x));
                ok.dedup();
                cols_all.push(cols);
                regs_all.push(ok);
                neg_all.push(None);
                sign_all.push(None);
                continue;
            }
            for h in &mine {
                if h.0 == Kind::Bit {
                    cols.insert(h.2 as u32, xor(&h.3, &f.bytes));
                }
            }
            let mut negs: BTreeMap<u32, &[u8]> = BTreeMap::new();
            for h in &mine {
                if h.0 == Kind::Neg {
                    negs.insert(h.2 as u32, &h.3);
                }
            }
            let m = mask(&cols);
            let bj = f.b0(j) as u64;
            // gaps: the bits below the highest learned bit not learned; lo: the lowest learned bit (0 with none)
            let g = cols.keys().next_back().map_or(0, |&t| ((1u64 << t) - 1) & !m);
            let lo = cols.keys().next().copied().unwrap_or(0);
            let (mut sign, mut low) = (None, None);
            let p = pred(&f.bytes, &cols, ((1u64 << lo).wrapping_neg() ^ bj) & m);
            if let (Some(n0), Some(p)) = (negs.get(&lo), p) {
                let sg = xor(&p, n0);
                for b in lo..64u32 {
                    let Some(nb) = negs.get(&b) else { break };
                    let v = (1u64 << b).wrapping_neg();
                    if (v ^ bj) & g != 0 {
                        break;
                    }
                    match pred(&f.bytes, &cols, (v ^ bj) & m) {
                        Some(q) if xor(&q, &sg) == *nb => low = Some(v as i64),
                        _ => break,
                    }
                }
                sign = Some(sg);
            }
            cols_all.push(cols);
            regs_all.push(Vec::new());
            neg_all.push(low);
            sign_all.push(if low.is_some() { sign } else { None });
        }
        let f = &mut self.forms[fi];
        f.cols = cols_all;
        f.regs = regs_all;
        f.neg = neg_all;
        f.sign = sign_all;
    }

    /// Every operand set as far as the form allows, and the bytes the form predicts for it:
    /// registers the one with the most bits differing from the base (the lowest such), numbers every learned bit.
    fn full(&self, f: &Form) -> (Vec<i64>, Vec<u8>) {
        let (mut v, mut want) = (f.base.clone(), f.bytes.clone());
        for (j, o) in f.ops.iter().enumerate() {
            let base = f.b0(j);
            let x = match &o.cls {
                Some(c) => {
                    let cl = &self.lib.classes[c];
                    let mut best: Option<i64> = None;
                    for n in &f.regs[j] {
                        let y = cl[self.lib.order(c, n)].0;
                        let key = |y: i64| (((y ^ base) as u64).count_ones(), std::cmp::Reverse(y as u64));
                        if best.is_none_or(|b| key(y) > key(b)) {
                            best = Some(y);
                        }
                    }
                    best.expect("the base register")
                }
                None => base ^ mask(&f.cols[j]) as i64,
            };
            let p = pred(&f.bytes, &f.cols[j], (x ^ base) as u64).expect("a predicted operand");
            want = xor(&want, &xor(&p, &f.bytes));
            v[j] = f.at_val(j, x, AT);
        }
        (v, want)
    }
}

/// The rule database of the library at `path`, as text (docs/RULEDB.md).
pub fn rule_db(path: &[u8]) -> Result<Vec<u8>> {
    let lib = Lib::new(path)?;
    let mut l = Learner { lib, forms: Vec::new(), known: HashMap::new() };
    l.learn();
    let lib = &l.lib;
    let mut out: Vec<u8> = Vec::new();
    let mut line = |parts: &[&[u8]]| {
        for p in parts {
            out.extend_from_slice(p);
        }
        out.push(b'\n');
    };
    line(&[VERSION]);
    let model = render(&lib.w, &lib.top, &lib.over);
    {
        let m: &[u8] = &model;
        line(&[m.strip_suffix(b"\n").unwrap_or(m)]);
    }
    for (c, regs) in &lib.classes {
        line(&[b"class ", c]);
        for (v, n) in regs {
            line(&[b"  reg ", &num(*v), b" ", n]);
        }
    }
    line(&[b"forms"]);
    for f in &l.forms {
        line(&[b"form ", lib.rid(f.rule).as_bytes(), format!(" {}", f.k).as_bytes()]);
        line(&[b"  path ", f.sig.as_bytes()]);
        line(&[b"  bytes ", &hexb(&f.bytes)]);
        if f.pc && f.rel == usize::MAX {
            line(&[b"  pc"]);
            continue;
        }
        for (j, o) in f.ops.iter().enumerate() {
            match &o.cls {
                Some(c) => {
                    line(&[b"  op ", &o.name, b" ", c, b" base ", lib.reg(c, f.base[j])]);
                    line(&[b"    regs ", &f.regs[j].join(&b' ')]);
                }
                None if j == f.rel => {
                    line(&[b"  op ", &o.name, format!(" num rel {} base ", f.bias).as_bytes(), &num(f.off)])
                }
                None => line(&[b"  op ", &o.name, b" num base ", &num(f.base[j])]),
            }
            for (i, col) in &f.cols[j] {
                line(&[format!("    col {} ", i).as_bytes(), &hexb(col)]);
            }
            if let (None, Some(n)) = (&o.cls, f.neg[j]) {
                line(&[b"    neg ", &num(n), b" sign ", &hexb(f.sign[j].as_deref().unwrap_or(b""))]);
            }
        }
        line(&[format!("  linear {}", f.linear as u8).as_bytes()]);
    }
    line(&[b"end"]);
    Ok(out)
}
