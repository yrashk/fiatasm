#pragma once
#include <bitset>
// Allocate while selecting. Each result has a required home in the slot ABI.
#include "../emit/buffer.hpp"
struct Variant {
    int tie = -1;
    bool commutes = false;
    vector<Bytes> forms;
};
struct Choice {
    Variant normal, live;
};
struct Compiler {
    int bank[4];
    Bytes stop;
    array<array<Bytes, 4>, 256> loads, stores;
    map<pair<int, I>, Choice> table;
    bool joint = true, cache = true;

    explicit Compiler(istream &input);
    void emit(Buf &out, span<const Node> block) const {
        out.n = 0;
        int last[256] = {};
        bitset<256> seen;
        for (int i = 0; i < int(block.size()); i++) {
            auto &v = block[i];
            if (v.kind < 0 || v.kind >= 27 || v.x < -1 || v.y < -1 || v.x >= 256 || v.y >= 256 ||
                v.d < 0 || v.d >= 256 || (v.x < 0) != (v.kind % 3 == 1) ||
                (v.y < 0) != (v.kind % 3 == 2) ||
                (v.kind >= 18 && (v.kind % 3 != 2 || v.k < 0 || v.k >= 64)))
                throw invalid_argument("invalid SSA node");
            for (int slot : {v.x, v.y}) {
                if (slot >= 0) {
                    last[slot] = i;
                    seen.set(slot);
                }
            }
            if (seen.test(v.d))
                throw invalid_argument("SSA slot redefined");
            seen.set(v.d);
        }
        I constants[4] = {};
        int held[4] = {-1, -1, -1, -1};
        auto find = [&](int slot) {
            for (int r = 0; r < 4; r++)
                if (slot >= 0 && held[r] == slot)
                    return r;
            return -1;
        };
        for (int i = 0; i < int(block.size()); i++) {
            auto [kind, k, x, y, d] = block[i];
            auto it = table.find({kind, k});
            bool direct = it != table.end();
            if (!direct) {
                it = table.find({kind - kind % 3, 0});
                if (it == table.end() || kind % 3 == 0)
                    throw runtime_error("no rule");
            }
            bool unary = direct && kind % 3;
            if (unary && x < 0)
                swap(x, y);
            auto alive = [&](int slot) { return slot >= 0 && last[slot] > i; };
            auto &choice = it->second;
            // If the tied value is still needed, consider the other operand
            // or a non-destructive form before allowing an eviction.
            bool keep = joint && choice.normal.tie == 0 && alive(x) && find(x) >= 0;
            if (keep && choice.normal.commutes && !alive(y)) {
                swap(x, y);
                keep = false;
            }
            auto &v = keep && !choice.live.forms.empty() ? choice.live : choice.normal;
            auto victim = [&](int avoid) {
                int best = -1, constant = -1;
                for (int r = 0; r < 4; r++)
                    if (r != avoid) {
                        if (held[r] == -2) {
                            constant = r;
                            continue;
                        }
                        if (!alive(held[r]))
                            return r;
                        if (best < 0 || last[held[r]] > last[held[best]])
                            best = r;
                    }
                return constant >= 0 ? constant : best;
            };
            auto ensure = [&](int slot, int avoid) {
                // A still-resident literal makes a new materializer unnecessary.
                if (slot < 0 && cache)
                    for (int j = 0; j < 4; j++)
                        if (held[j] == -2 && constants[j] == k)
                            return j;
                int r = find(slot);
                if (r >= 0)
                    return r;
                r = victim(avoid);
                if (slot < 0)
                    materialize(out, bank[r], U(k));
                else
                    out.copy(loads[slot][r]);
                if (cache && slot < 0) {
                    constants[r] = k;
                    held[r] = -2;
                } else
                    held[r] = slot;
                return r;
            };
            int a = ensure(x, unary ? -1 : find(y));
            int b = unary ? -1 : ensure(y, a);
            int dest = v.tie == 0 ? a : v.tie == 1 ? b : victim(-1);
            int code = dest * 4 + a;
            if (!unary)
                code = code * 4 + b;
            out.copy(v.forms.at(code));
            held[dest] = d;
            out.copy(stores[d][dest]);
        }
        out.copy(stop);
    }
};
inline Compiler::Compiler(istream &input) {
    for (auto &r : bank)
        input >> r;
    stop = readbytes(input);
    for (int i = 0; i < 256; i++)
        for (int j = 0; j < 4; j++) {
            loads[i][j] = readbytes(input);
            stores[i][j] = readbytes(input);
        }
    int n;
    input >> n;
    while (n-- > 0) {
        int kind, tie, count;
        bool commutes, alt;
        I k;
        input >> kind >> k >> tie >> commutes >> alt >> count;
        if (!input || (count != 16 && count != 64) || tie < -1 || tie >= 2)
            throw invalid_argument("bad template");
        auto &choice = table[{kind, k}];
        auto &v = alt ? choice.live : choice.normal;
        v.tie = tie;
        v.commutes = commutes;
        while (count-- > 0)
            v.forms.push_back(readbytes(input));
    }
}
