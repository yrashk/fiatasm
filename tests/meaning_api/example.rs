use fiat::meaning::*;
fn show(p: Program, args: &[&str]) {
    #[cfg(fp_compile)]
    {
        let mut buf = vec![0; 16 * (128 * 256 + 32)];
        for t in [Target::X64, Target::A64, Target::Rv64im] {
            for b in p.compile(t, &mut buf).unwrap() {
                print!("{b:02x}");
            }
            println!();
        }
    }
    println!("{}={}", p.source().unwrap(), p.evaluate(args).unwrap());
}
fn main() {
    let yes = Block::new().assign("x", 6);
    let step = Meaning::new(
        "step",
        &["x"],
        Block::new()
            .if_else(
                bin("x", "==", 0),
                yes,
                Some(Block::new().assign("x", bin("x", "+", 1))),
            )
            .ret("x"),
    );
    let body = Block::new()
        .call("x", step.name, &["x"])
        .assign("n", bin("n", "-", 1));
    let run = Meaning::new(
        "run",
        &["x", "n"],
        Block::new().while_do("n", body).ret("x"),
    );
    let mut program = Program::new().with(step).with(run.clone());
    let Statement::If(_, yes, _) = &mut program.functions[0].body.statements[0] else {
        panic!()
    };
    let Statement::Assign(_, Expr::Value(v)) = &mut yes.statements[0] else {
        panic!()
    };
    assert_eq!(*v, Atom::Literal(6));
    *v = 7.into();
    show(program, &["18446744073709551615", "3"]);
    show(
        Program::new().with(Meaning::new("limit", &[], Block::new().ret(u64::MAX))),
        &[],
    );
    let body = Block::new()
        .load("v", 8, "p", 0)
        .store(8, "p", 0, "v")
        .advance("p", 1);
    show(
        Program::new().with(Meaning {
            name: "consume",
            params: vec![("p", Type::Bytes), ("n", Type::U64)],
            body: Block::new().while_do(bin("n", ">=", 1), body).ret("n"),
            result: Type::U64,
        }),
        &["0x0102", "2"],
    );
    show(
        Program::new().with(Meaning {
            name: "apply",
            params: vec![("d", Type::Bytes), ("s", Type::Bytes), ("n", Type::U64)],
            body: Block::new().map("d", "s", "^", true),
            result: Type::Bytes,
        }),
        &["0xff0f", "0x0f01", "2"],
    );
    for f in [
        run,
        Meaning::new("bad\nend", &[], Block::new().ret(0)),
        Meaning::new("bad", &[], Block::new().ret(bin(0, "+ 1\nreturn", 3))),
    ] {
        assert!(Program::new().with(f).source().is_none());
    }
}
