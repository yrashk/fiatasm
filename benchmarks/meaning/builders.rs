use fiat::meaning::*;
use std::time::Instant;
fn build(n: u64) -> Program<'static> {
    Program::new().with(Meaning::new(
        "mix",
        &["x"],
        Block::new()
            .assign("x", bin("x", "*", 9))
            .ret(bin("x", "+", n)),
    ))
}
fn main() {
    let p = build(11);
    let mut out = vec![0; 32800];
    for round in 0..10 {
        for (a, t) in [Target::X64, Target::A64, Target::Rv64im]
            .into_iter()
            .enumerate()
        {
            for k in 1..=2 {
                let start = Instant::now();
                let mut sum = 0;
                for i in 0..100000 {
                    let fresh;
                    let obj = if k == 1 {
                        &p
                    } else {
                        fresh = build(i & 127);
                        &fresh
                    };
                    sum += obj.compile(t, &mut out).unwrap().len();
                }
                let ns = start.elapsed().as_nanos() as f64 / 100000.;
                if round > 0 {
                    println!("{round},{a},{k},{ns:.2},{sum}");
                }
            }
        }
    }
}
