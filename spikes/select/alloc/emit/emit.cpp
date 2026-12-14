// Compile SSA slices to functions over a caller-owned array of i64 slots.
#include <algorithm>
#include <array>
#include <bit>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <map>
#include <span>
#include <stdexcept>
#include <vector>
using namespace std;
using U = uint64_t;
using I = int64_t;
U ashr(U x, unsigned n) { return U(bit_cast<I>(x) >> n); }
struct Buf {
    array<unsigned char, 65536> data;
    size_t n = 0;
    void put(unsigned size, U x) {
        if (size > 8 || n + size > data.size())
            throw runtime_error("overflow");
        for (unsigned i = 0; i < size; i++)
            data[n++] = x >> (8 * i);
    }
    void copy(span<const unsigned char> bytes) {
        if (n + bytes.size() > data.size())
            throw runtime_error("overflow");
        memcpy(data.data() + n, bytes.data(), bytes.size());
        n += bytes.size();
    }
    void dump() const {
        const char *hex = "0123456789abcdef";
        for (size_t i = 0; i < n; i++)
            cout << hex[data[i] >> 4] << hex[data[i] & 15];
        cout << '\n';
    }
};
#include "code.hpp"
using Bytes = vector<unsigned char>;
Bytes readbytes() {
    string s;
    cin >> s;
    if (s.empty() || s.size() % 2)
        throw runtime_error("bad bytes");
    Bytes result;
    for (size_t j = 0; j < s.size(); j += 2)
        result.push_back(stoul(s.substr(j, 2), nullptr, 16));
    return result;
}
struct Node {
    int kind;
    I k;
    int x, y, d;
};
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
    cin >> n;
    vector<vector<Node>> blocks(n);
    size_t ops = 0;
    for (auto &b : blocks) {
        int len;
        cin >> len;
        b.resize(len);
        ops += len;
        for (auto &v : b)
            cin >> v.kind >> v.k >> v.x >> v.y >> v.d;
    }
    using Clock = chrono::steady_clock;
    for (int rounds : {1, int(1000000 / blocks.size() + 1)}) {
        size_t total = 0;
        auto begin = Clock::now();
        for (int r = 0; r < rounds; r++)
            for (auto &b : blocks) {
                c.emit(out, b);
                asm volatile("" ::"r"(out.data.data()) : "memory");
                total += out.n;
            }
        auto ns = chrono::duration_cast<chrono::nanoseconds>(Clock::now() - begin).count();
        cerr << rounds << " rounds " << ops << " ops " << blocks.size() << " blocks " << total / rounds
             << " bytes " << double(ns) / (rounds * blocks.size()) << " ns/block\n";
    }
    for (auto &b : blocks) {
        c.emit(out, b);
        out.dump();
    }
}
