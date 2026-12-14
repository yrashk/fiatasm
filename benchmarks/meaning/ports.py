"""Run from repo root with a quiet CPU. Interpreter timings include parsing."""

import argparse
from pathlib import Path
import subprocess as sp
from statistics import median
import sys
import tempfile
import time

sys.path.insert(0, "ports/python")
from fiat.function import evaluate

root = Path.cwd()
inputs = {
    "gcd": [1071, 462],
    "clamp": [7, 4, 6],
    "sum": [17, 12],
    "mix": [0, 1],
    "pressure": [5, 4, 10, 3, 2, 7],
}
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--calls", action="store_true")
directory = Path("examples/meaning")
if parser.parse_args().calls:
    directory = Path("benchmarks/meaning/calls")
    inputs = {"splitmix": [123, 5], "murmur": [7, 13], "lcm": [35, 4], "xxh8": [123, 456]}
loops = 10000


def timed(cmd):
    before = time.perf_counter_ns()
    output = sp.check_output(cmd)
    elapsed = time.perf_counter_ns() - before
    if output != f"{expected}\n".encode():
        raise ValueError(output)
    return elapsed


def measure(cmd):
    timed(cmd)
    return median(timed(cmd) for _ in range(7)) / 1e6


with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    (d / "warm.c").write_text("""
#define _POSIX_C_SOURCE 200809L
#include "ports/common/meaning.h"
#include <time.h>
int main(int argc,char**argv){
  if(argc<4)return 1;
  uint64_t expected=strtoull(argv[3],NULL,10);
  char*src=m_read(argv[1]);
  char mapped[65539];
  if(!src)return 1;
  int n=atoi(argv[2]);
  struct timespec start,end;clock_gettime(CLOCK_MONOTONIC,&start);
  for(int i=0;i<n;i++){
    uint64_t v;
    if(m_eval(src,argc-4,(const char*const*)(argv+4),&v,mapped)||v!=expected)return 1;
  }
  clock_gettime(CLOCK_MONOTONIC,&end);
  printf("%.2f\\n",((end.tv_sec-start.tv_sec)*1e9+(end.tv_nsec-start.tv_nsec))/n);
  free(src);
}
""")
    (d / "warm.rs").write_text(f'#[path="{root}/ports/rust/src/function.rs"] mod meaning;\n' + """
fn main(){
 let a:Vec<_>=std::env::args().collect();
 let src=std::fs::read_to_string(&a[1]).unwrap();
 let n=a[2].parse::<usize>().unwrap();
 let expected=a[3].as_str();
 let t=std::time::Instant::now();
 for _ in 0..n{assert_eq!(meaning::run(&src,&a[4..]).as_deref(),Some(expected));}
 println!("{}",t.elapsed().as_nanos()/n as u128);
}
""")
    (d / "warm.mts").write_text(
        f'import {{evaluate}} from "{root}/ports/ts/src/function.ts";\n' + """
import { readFileSync } from 'node:fs';
const s=readFileSync(process.argv[2],'utf8'), n=Number(process.argv[3]), expected=BigInt(process.argv[4]),args=process.argv.slice(5);
for(let j=0;j<3000;j++)evaluate(s,args);
const t=process.hrtime.bigint();
for(let i=0;i<n;i++)if(evaluate(s,args)!==expected)throw Error();
console.log(Number(process.hrtime.bigint()-t)/n);
"""
    )
    for lang, compiler, standard in [("c", "cc", "c99"), ("cpp", "c++", "c++20")]:
        sp.check_call([compiler, "-O2", "-std=" + standard, "-I.", d / "warm.c", "-o", d / lang])
    sp.check_call(["rustc", "-O", "--edition=2021", "-Adead_code", d / "warm.rs", "-o", d / "rust"])
    print("port example parse+eval_ns cli_ms")
    for lang in ["c", "cpp", "rust", "python", "ts"]:
        for name, values in inputs.items():
            args = list(map(str, values))
            path = directory / (name + ".meaning")
            src = path.read_text()
            expected = evaluate(src, args)
            if lang == "python":

                def sample():
                    t = time.perf_counter_ns()
                    for _ in range(1000):
                        if evaluate(src, args) != expected:
                            raise ValueError
                    return (time.perf_counter_ns() - t) / 1000

            else:
                cmd = (
                    ["node", "--no-warnings", "--experimental-strip-types", d / "warm.mts"]
                    if lang == "ts"
                    else [d / lang]
                )

                def sample():
                    return float(sp.check_output([*cmd, path, str(loops), str(expected), *args]))

            cli = f"ports/{lang}/fiat-" + ("py" if lang == "python" else lang)
            print(
                lang,
                name,
                round(median(sample() for _ in range(5)), 1),
                round(measure([cli, "--eval-meaning", path, *args]), 2),
                flush=True,
            )
