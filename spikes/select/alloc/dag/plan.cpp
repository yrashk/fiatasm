// Warm basic-block planning over immutable, checked bindings.
#include <chrono>
#include <cstdint>
#include <iostream>
#include <map>
#include <stdexcept>
#include <vector>
using namespace std;
using Word = int64_t;
struct Key {
    int kind;
    Word literal;
    auto operator<=>(const Key &) const = default;
};
struct Step {
    Key key;
    int op = -1, make = -1, source = -1;
};
struct Planner {
    map<Key, int> rules;
    map<pair<Word, Word>, int> transitions;
    int lookup(Key k) const {
        auto it = rules.find(k);
        return it == rules.end() ? -1 : it->second;
    }
    int run(vector<Step> &block, bool share) const {
        int count = 0;
        for (int i = 0; i < int(block.size()); ++i) {
            auto &s = block[i];
            auto [kind, k] = s.key;
            s.op = lookup(s.key);
            s.make = s.source = -1;
            if (s.op < 0 && kind % 3) {
                int binary = lookup({kind - kind % 3, 0});
                int load = lookup({-1, k});
                if (load < 0)
                    load = lookup({-2, 0});
                if (binary < 0 || load < 0)
                    continue;
                s.op = binary;
                s.make = load;
                if (share) {
                    // Only previously emitted materializations dominate here.
                    for (int j = i - 1; j >= 0; --j) {
                        auto &prev = block[j];
                        if (prev.make < 0)
                            continue;
                        if (prev.key.literal == k) {
                            s.source = j;
                            s.make = -1;
                            break;
                        }
                        if (s.source < 0) {
                            auto it = transitions.find({prev.key.literal, k});
                            if (it != transitions.end()) {
                                s.source = j;
                                s.make = it->second;
                            }
                        }
                    }
                }
            }
            count += s.op >= 0;
        }
        return count;
    }
};
int main() {
    Planner p;
    // A nonnegative kind is 3*opcode + {register, left literal, right literal}.
    // -1 denotes a constant and -2 the deferred materializer.
    cin.exceptions(ios::failbit | ios::badbit);
    int n, id;
    Key key{};
    cin >> n;
    while (n-- > 0) {
        cin >> key.kind >> key.literal >> id;
        p.rules.emplace(key, id);
    }
    cin >> n;
    while (n-- > 0) {
        Word a, b;
        cin >> a >> b >> id;
        p.transitions.emplace(pair{a, b}, id);
    }
    vector<vector<Step>> blocks;
    cin.exceptions(ios::badbit);
    while (cin >> n && n > 0) {
        auto &b = blocks.emplace_back(n);
        for (auto &s : b)
            if (!(cin >> s.key.kind >> s.key.literal))
                throw runtime_error("bad block");
    }
    if (blocks.empty())
        return 1;
    for (bool share : {false, true}) {
        for (auto &b : blocks)
            p.run(b, share);
        int rounds = 1 + 1000000 / blocks.size();
        int64_t total = 0;
        auto t = chrono::steady_clock::now();
        for (int i = 0; i < rounds; i++)
            for (auto &b : blocks)
                total += p.run(b, share);
        auto ns = chrono::duration_cast<chrono::nanoseconds>(chrono::steady_clock::now() - t).count();
        cerr << blocks.size() << " nonempty blocks, share=" << share << " covered=" << total / rounds
             << " ns/block=" << double(ns) / (rounds * blocks.size()) << "\n";
        for (auto &b : blocks)
            for (auto &s : b)
                cout << s.op << ' ' << s.make << ' ' << s.source << '\n';
    }
}
