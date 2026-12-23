"""Show denominators, sizes and paired CPU time changes for a benchmark directory."""
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
from statistics import median
import sys


def report(root):
    sizes = list(csv.DictReader((root/"stats.csv").read_text().splitlines()))
    for a in ("rv64","a64","x64"):
        rules = json.loads((root/(a+".json")).read_text())["rules"]
        print(a, len(rules), "rules", Counter(len(p) for _,p in rules))
        for mode in ("orig","neutral","priced"):
            rows = [r for r in sizes if r["arch"]==a and r["mode"]==mode]
            assert len(rows)==27
            print(mode, {k:sum(int(r[k]) for r in rows) for k in ("bytes","insns","moves")})
            sites = Counter()
            for line in (root/(a+".res")).read_text().splitlines():
                words = line.split()
                if words[1]!=mode:
                    continue
                if words[3]=="eligible":
                    print(line)
                else:
                    sites[int(words[3]),int(words[4])] += int(words[5])
            if sites:
                print("source nodes, instructions",sites)
    times = defaultdict(lambda:defaultdict(dict))
    for row in csv.DictReader((root/"runtime.csv").read_text().splitlines()):
        times[row["arch"],row["workload"]][row["variant"]][int(row["pair"])] = int(row["ns"])
    for key, modes in times.items():
        baseline = modes["orig"]
        print(*key, "LLVM median ns", median(baseline.values()))
        for mode in ("neutral","priced"):
            assert modes[mode].keys()==baseline.keys()
            delta = [100*(modes[mode][i]/t-1) for i,t in baseline.items()]
            print(mode, "paired median %+.2f%%" % median(delta), "faster",
                  sum(d<0 for d in delta), "of", len(delta))
        if "self" in modes:
            print("identical self-host control median ns",median(modes["self"].values()))


if __name__=="__main__":
    report(Path(sys.argv[1]))
