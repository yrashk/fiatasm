#include "buffer.hpp"
struct Rule {
    int tie;
    Bytes bytes;
};
struct Compiler {
    Bytes start, stop;
    map<pair<int, I>, Rule> table;
    vector<array<Bytes, 3>> loads;
    vector<Bytes> stores;
    void emit(Buf &out, span<const Node> block) const {
        out.n = 0;
        out.copy(start);
        for (auto [kind, k, x, y, d] : block) {
            auto it = table.find({kind, k});
            if (it == table.end()) {
                if (kind % 3 == 0)
                    throw runtime_error("no register form");
                it = table.find({(kind % 30) - kind % 3, 0});
                if (it == table.end())
                    throw runtime_error("no fallback");
                int lit = kind % 3 - 1;
                materialize(out, regs[it->second.tie == lit ? 0 : lit + 1], U(k));
            }
            auto &rule = it->second;
            int j = 0;
            for (int s : {x, y})
                if (s >= 0) {
                    int operand = kind % 3 && it->first.first % 3 ? 0 : j;
                    out.copy(loads.at(s)[rule.tie == operand ? 0 : operand + 1]);
                    j++;
                } else
                    j++;
            out.copy(rule.bytes);
            out.copy(stores.at(d));
        }
        out.copy(stop);
    }
};
int main(int argc, char **) {
    Buf out;
    if (argc > 1) {
        int r;
        I k;
        while (cin >> r >> k) {
            if (r < 0 || r > 2)
                return 2;
            out.n = 0;
            bool stock = materialize(out, regs[r], U(k));
            cout << stock << " ";
            out.dump();
        }
        return 0;
    }
    cin.exceptions(ios::failbit | ios::badbit);
    Compiler c;
    c.start = readbytes();
    c.stop = readbytes();
    int n;
    cin >> n;
    c.loads.resize(n);
    for (auto &l : c.loads) {
        for (auto &b : l)
            b = readbytes();
        c.stores.push_back(readbytes());
    }
    cin >> n;
    while (n-- > 0) {
        int kind, tie;
        I k;
        cin >> kind >> k >> tie;
        c.table.emplace(pair{kind, k}, Rule{tie, readbytes()});
    }
    return benchmark(c, out);
}
