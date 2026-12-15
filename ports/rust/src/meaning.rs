//! Inspectable meaning functions. Strings borrow names from the caller.
//! Source validation and execution use the same interpreter as the CLI.
use std::fmt::Write;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
/// One argument of a scalar operation.
pub enum Atom<'a> {
    /// A parameter or local binding.
    Name(&'a str),
    /// An unsigned 64-bit constant.
    Literal(u64),
}
impl<'a> From<&'a str> for Atom<'a> {
    fn from(x: &'a str) -> Self {
        Self::Name(x)
    }
}
impl From<u64> for Atom<'_> {
    fn from(x: u64) -> Self {
        Self::Literal(x)
    }
}
#[derive(Clone, Copy, Debug)]
/// A single expression in the meaning language.
pub enum Expr<'a> {
    /// Copy a name or literal.
    Value(Atom<'a>),
    /// Combine two atoms using an operator token.
    Binary(Atom<'a>, &'a str, Atom<'a>),
}
impl<'a, T: Into<Atom<'a>>> From<T> for Expr<'a> {
    fn from(v: T) -> Self {
        Self::Value(v.into())
    }
}
/// Build a binary expression. Shifts require a literal count.
pub fn bin<'a>(a: impl Into<Atom<'a>>, op: &'a str, b: impl Into<Atom<'a>>) -> Expr<'a> {
    Expr::Binary(a.into(), op, b.into())
}
#[derive(Clone, Copy, Debug)]
/// Parameter or result type.
pub enum Type {
    /// Wrapping unsigned integer.
    U64,
    /// Byte range or map result.
    Bytes,
}
impl Type {
    fn text(self) -> &'static str {
        match self {
            Self::U64 => "u64",
            Self::Bytes => "bytes",
        }
    }
}
#[derive(Clone, Debug)]
/// One structured statement.
pub enum Statement<'a> {
    /// Set a binding to an expression.
    Assign(&'a str, Expr<'a>),
    /// Exit with the expression value.
    Return(Expr<'a>),
    /// Test, true block and optional false block.
    If(Expr<'a>, Block<'a>, Option<Block<'a>>),
    /// Test before each iteration.
    While(Expr<'a>, Block<'a>),
    /// Destination, earlier function name and arguments.
    Call(&'a str, &'a str, Vec<&'a str>),
    /// Destination, bit width, cursor and byte offset.
    Load(&'a str, u8, &'a str, u64),
    /// Bit width, cursor, byte offset and value.
    Store(u8, &'a str, u64, Atom<'a>),
    /// Cursor and consumed byte count.
    Advance(&'a str, u64),
    /// Destination, source, operator and disjoint promise.
    Map(&'a str, &'a str, &'a str, bool),
}
#[derive(Default, Clone, Debug)]
/// Ordered statements, including nested control flow.
pub struct Block<'a> {
    /// Statements in execution order.
    pub statements: Vec<Statement<'a>>,
}
impl<'a> Block<'a> {
    /// Start an empty builder.
    pub fn new() -> Self {
        Self::default()
    }
    /// Append a statement and return the extended block.
    pub fn push(mut self, s: Statement<'a>) -> Self {
        self.statements.push(s);
        self
    }
    /// Create or update a local binding.
    pub fn assign(self, d: &'a str, v: impl Into<Expr<'a>>) -> Self {
        self.push(Statement::Assign(d, v.into()))
    }
    /// Return a scalar value.
    pub fn ret(self, v: impl Into<Expr<'a>>) -> Self {
        self.push(Statement::Return(v.into()))
    }
    /// Append a conditional with an optional else block.
    pub fn if_else(self, c: impl Into<Expr<'a>>, yes: Self, no: Option<Self>) -> Self {
        self.push(Statement::If(c.into(), yes, no))
    }
    /// Repeat the body while the condition is nonzero.
    pub fn while_do(self, c: impl Into<Expr<'a>>, body: Self) -> Self {
        self.push(Statement::While(c.into(), body))
    }
    /// Invoke an earlier definition with named arguments.
    pub fn call(self, d: &'a str, callee: &'a str, args: &[&'a str]) -> Self {
        self.push(Statement::Call(d, callee, args.to_vec()))
    }
    /// Read 8, 32 or 64 bits at a byte offset.
    pub fn load(self, d: &'a str, bits: u8, p: &'a str, off: u64) -> Self {
        self.push(Statement::Load(d, bits, p, off))
    }
    /// Store 8, 32 or 64 bits at a byte offset.
    pub fn store(self, bits: u8, p: &'a str, off: u64, v: impl Into<Atom<'a>>) -> Self {
        self.push(Statement::Store(bits, p, off, v.into()))
    }
    /// Consume bytes from the cursor and its length.
    pub fn advance(self, p: &'a str, n: u64) -> Self {
        self.push(Statement::Advance(p, n))
    }
    /// Map two ranges. Use an empty operator for copy.
    pub fn map(self, d: &'a str, s: &'a str, op: &'a str, disjoint: bool) -> Self {
        self.push(Statement::Map(d, s, op, disjoint))
    }
}
#[derive(Clone, Debug)]
/// A named function with its signature and body.
pub struct Meaning<'a> {
    /// Function name.
    pub name: &'a str,
    /// Ordered parameter names and types.
    pub params: Vec<(&'a str, Type)>,
    /// Structured function body.
    pub body: Block<'a>,
    /// Return type.
    pub result: Type,
}
impl<'a> Meaning<'a> {
    /// Build a function with scalar parameters and a scalar result.
    pub fn new(name: &'a str, params: &[&'a str], body: Block<'a>) -> Self {
        Self {
            name,
            params: params.iter().map(|&v| (v, Type::U64)).collect(),
            body,
            result: Type::U64,
        }
    }
}
#[derive(Default, Clone, Debug)]
/// A standalone function or ordered module.
pub struct Program<'a> {
    /// Definitions in order, with entry last.
    pub functions: Vec<Meaning<'a>>,
}
fn id(s: &str) -> Option<&str> {
    let mut bytes = s.bytes();
    if !matches!(bytes.next(), Some(b'a'..=b'z' | b'A'..=b'Z' | b'_'))
        || !bytes.all(|b| b.is_ascii_alphanumeric() || b == b'_')
    {
        return None;
    }
    Some(s)
}
fn atom(a: Atom) -> Option<String> {
    Some(match a {
        Atom::Name(n) => id(n)?.into(),
        Atom::Literal(x) => x.to_string(),
    })
}
fn expr(e: Expr) -> Option<String> {
    match e {
        Expr::Value(a) => atom(a),
        Expr::Binary(a, op, b)
            if [
                "+", "-", "*", "/", "%", "&", "|", "^", "<<", ">>", "==", "!=", "<", "<=", ">",
                ">=",
            ]
            .contains(&op) =>
        {
            Some(format!("{} {op} {}", atom(a)?, atom(b)?))
        }
        _ => None,
    }
}
fn render(b: &Block, out: &mut String, depth: usize) -> Option<()> {
    use Statement::*;
    if depth > 32 {
        return None;
    }
    for s in &b.statements {
        match s {
            Assign(d, e) => writeln!(out, "{} = {}", id(d)?, expr(*e)?),
            Return(e) => writeln!(out, "return {}", expr(*e)?),
            If(e, body, _) | While(e, body) => {
                writeln!(
                    out,
                    "{} {}",
                    if matches!(s, If(..)) { "if" } else { "while" },
                    expr(*e)?
                )
                .ok()?;
                render(body, out, depth + 1)?;
                if let If(_, _, Some(other)) = s {
                    out.push_str("else\n");
                    render(other, out, depth + 1)?;
                }
                writeln!(out, "end")
            }
            Call(d, f, a) => {
                for v in a {
                    id(v)?;
                }
                writeln!(out, "{} = call {}({})", id(d)?, id(f)?, a.join(", "))
            }
            Load(d, w, p, o) => writeln!(out, "{} = load{} {} {}", id(d)?, w, id(p)?, o),
            Store(w, p, o, v) => writeln!(out, "store{} {} {} {}", w, id(p)?, o, atom(*v)?),
            Advance(p, n) => writeln!(out, "advance {} {}", id(p)?, n),
            Map(d, s, op, disjoint) => {
                if !["", "&", "|", "^"].contains(op) {
                    return None;
                }
                write!(out, "map {} = ", id(d)?).ok()?;
                if !op.is_empty() {
                    write!(out, "{d} {op} ").ok()?;
                }
                writeln!(
                    out,
                    "{}{}",
                    id(s)?,
                    if *disjoint { " disjoint" } else { "" }
                )
            }
        }
        .ok()?;
        if out.len() > 65536 {
            return None;
        }
    }
    Some(())
}
impl<'a> Program<'a> {
    /// Start an empty builder.
    pub fn new() -> Self {
        Self::default()
    }
    /// Append a function. The last definition is the entry point.
    pub fn with(mut self, f: Meaning<'a>) -> Self {
        self.functions.push(f);
        self
    }
    /// Render and validate, returning None on invalid input.
    pub fn source(&self) -> Option<String> {
        if !(1..=16).contains(&self.functions.len()) {
            return None;
        }
        let mut out = String::new();
        if self.functions.len() > 1 {
            out.push_str("module\n");
        }
        for (i, f) in self.functions.iter().enumerate() {
            if i > 0 {
                out.push_str("---\n");
            }
            write!(out, "meaning {}(", id(f.name)?).ok()?;
            for (j, (name, kind)) in f.params.iter().enumerate() {
                if j > 0 {
                    out.push_str(", ");
                }
                write!(out, "{}: {}", id(name)?, kind.text()).ok()?;
            }
            writeln!(out, ") -> {}", f.result.text()).ok()?;
            render(&f.body, &mut out, 0)?;
            out.push_str("end\n");
        }
        crate::function::valid(&out).then_some(out)
    }
    /// Run with CLI argument spelling. Returns None on validation or execution failure.
    pub fn evaluate(&self, args: &[&str]) -> Option<String> {
        crate::function::run(
            &self.source()?,
            &args.iter().map(|s| s.to_string()).collect::<Vec<_>>(),
        )
    }
}

/// Target of the optional native meaning compiler.
#[derive(Clone, Copy)]
#[repr(i32)]
pub enum Target {
    /// System V AMD64.
    X64,
    /// AArch64.
    A64,
    /// RV64IM.
    Rv64im,
}

struct Records(Vec<u8>);
impl Records {
    fn string(&mut self, s: &str) -> Option<()> {
        if s.len() > 63 || s.as_bytes().contains(&0) {
            return None;
        }
        self.0.extend_from_slice(s.as_bytes());
        self.0.push(0);
        Some(())
    }
    fn atom(&mut self, a: Atom) -> Option<()> {
        match a {
            Atom::Name(n) => {
                self.0.push(1);
                self.string(id(n)?)?;
            }
            Atom::Literal(n) => {
                self.0.push(0);
                self.0.extend_from_slice(&n.to_le_bytes());
            }
        }
        Some(())
    }
    fn expr(&mut self, e: Expr) -> Option<()> {
        match e {
            Expr::Value(v) => {
                self.atom(v)?;
                self.0.push(0);
            }
            Expr::Binary(a, op, b) => {
                self.atom(a)?;
                self.0.push(1);
                self.string(op)?;
                self.atom(b)?;
            }
        }
        Some(())
    }
    fn block(&mut self, b: &Block, depth: usize) -> Option<()> {
        use Statement::*;
        if depth > 32 || b.statements.len() > 256 {
            return None;
        }
        self.0
            .extend_from_slice(&(b.statements.len() as u16).to_le_bytes());
        for s in &b.statements {
            match s {
                Assign(d, e) => {
                    self.0.push(0);
                    self.string(d)?;
                    self.expr(*e)?;
                }
                Return(e) => {
                    self.0.push(1);
                    self.expr(*e)?;
                }
                If(e, y, n) => {
                    self.0.push(2);
                    self.expr(*e)?;
                    self.block(y, depth + 1)?;
                    if let Some(no) = n {
                        self.block(no, depth + 1)?;
                    } else {
                        self.0.extend([0, 0]);
                    }
                }
                While(e, body) => {
                    self.0.push(3);
                    self.expr(*e)?;
                    self.block(body, depth + 1)?;
                }
                Call(d, f, args) => {
                    self.0.push(4);
                    self.string(d)?;
                    self.string(f)?;
                    self.0.push(args.len().try_into().ok()?);
                    for arg in args {
                        self.string(arg)?;
                    }
                }
                Load(d, w, p, o) => {
                    self.0.push(5);
                    self.string(d)?;
                    self.string(p)?;
                    self.0.push(*w);
                    self.0.extend(o.to_le_bytes());
                }
                Store(w, p, o, v) => {
                    self.0.push(6);
                    self.string(p)?;
                    self.0.push(*w);
                    self.0.extend(o.to_le_bytes());
                    self.atom(*v)?;
                }
                Advance(p, n) => {
                    self.0.push(7);
                    self.string(p)?;
                    self.0.extend(n.to_le_bytes());
                }
                Map(d, s, op, disjoint) => {
                    self.0.push(8);
                    self.string(d)?;
                    self.string(s)?;
                    self.string(op)?;
                    self.0.push(*disjoint as u8);
                }
            }
            if self.0.len() > 1048576 {
                return None;
            }
        }
        Some(())
    }
}
impl Program<'_> {
    /// Link libmeaning when using this method. Returns the initialized prefix of out.
    pub fn compile<'b>(&self, target: Target, out: &'b mut [u8]) -> Option<&'b [u8]> {
        unsafe extern "C" {
            fn fp_compile_records(
                data: *const u8,
                n: usize,
                t: i32,
                out: *mut u8,
                cap: usize,
            ) -> usize;
        }
        if !(1..=16).contains(&self.functions.len()) {
            return None;
        }
        let mut r = Records(Vec::with_capacity(128));
        r.0.extend([1, self.functions.len() as u8]);
        for f in &self.functions {
            r.string(f.name)?;
            r.0.push(f.params.len().try_into().ok()?);
            for (n, t) in &f.params {
                r.string(n)?;
                r.0.push(matches!(t, Type::Bytes) as u8);
            }
            r.0.push(matches!(f.result, Type::Bytes) as u8);
            r.block(&f.body, 0)?;
        }
        // SAFETY: distinct live slices, explicit capacities, no retained pointers.
        let n = unsafe {
            fp_compile_records(
                r.0.as_ptr(),
                r.0.len(),
                target as i32,
                out.as_mut_ptr(),
                out.len(),
            )
        };
        if n == 0 {
            None
        } else {
            out.get(..n)
        }
    }
}
