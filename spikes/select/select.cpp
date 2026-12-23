// Offline closure of fiatm synth results. The input stream uses one row per
// basic block, a slash for a barrier and a comma between single-use operations.
#include <algorithm>
#include <array>
#include <bit>
#include <chrono>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

using namespace std;
using Word = uint64_t;
using Key = array<Word, 8>;
enum Op { Shl, Lshr, Ashr, And, Or, Xor, Barrier };
struct Step {
    Op op;
    Word k;
    void apply(Key &key) const {
        for (auto &x : key) {
            switch (op) {
            case Shl:
                x <<= k;
                break;
            case Lshr:
                x >>= k;
                break;
            case Ashr:
                x = bit_cast<int64_t>(x) >> k;
                break;
            case And:
                x &= k;
                break;
            case Or:
                x |= k;
                break;
            case Xor:
                x ^= k;
                break;
            case Barrier:
                throw logic_error("barrier");
            }
        }
    }
};

Step parse(const string &name, const string &arg) {
    static const string names[] = {"shl", "lshr", "ashr", "and", "or", "xor"};
    auto p = find(begin(names), end(names), name);
    size_t n;
    Word k = stoull(arg, &n);
    if (p == end(names) || n != arg.size() || (p - names < And && k >= 64))
        throw runtime_error("invalid step: " + name + " " + arg);
    return {Op(p - names), k};
}

// Each output bit is constant, an input bit or its complement. Give the
// input columns codes 1..64. Complements have codes 191..254, constants
// 0 and 255. Equality on these eight words is exact for this grammar.
constexpr Key inputKey() {
    Key a{};
    for (int i = 0; i < 64; i++)
        for (int j = 0; j < 8; j++)
            a[j] |= Word(((i + 1) >> j) & 1) << i;
    return a;
}

struct Hash {
    size_t operator()(const Key &key) const {
        Word h = 0;
        for (auto x : key)
            h = (h ^ x) * 0x9e3779b97f4a7c15ULL + (h >> 32);
        return h ^ (h >> 31);
    }
};
constexpr int depth = 3;
struct Path {
    array<uint16_t, depth> ids{};
    int size = 0;
};
struct Atom {
    Step step;
    string bytes, stmt;
};
struct Index {
    vector<Atom> atoms;
    unordered_map<Key, Path, Hash> paths;
    vector<int> wrappers;
    explicit Index(istream &in) {
        string name, arg, bytes, stmt;
        size_t generators = 0;
        while (in >> name >> arg >> bytes) {
            if (!name.starts_with("direct.")) {
                if (generators != atoms.size())
                    throw runtime_error("generators must precede direct forms");
                ++generators;
            } else
                name.erase(0, 7);
            getline(in, stmt);
            if (atoms.size() == 65536 || bytes.size() % 2 ||
                bytes.find_first_not_of("0123456789abcdef") != string::npos)
                throw runtime_error("bad basis");
            atoms.push_back({parse(name, arg), bytes, stmt});
        }
        if (!generators)
            throw runtime_error("empty basis");
        paths.reserve(600000);
        paths.emplace(inputKey(), Path{});
        vector<Key> level{inputKey()};
        for (int d = 1; d <= depth; d++) {
            vector<Key> next;
            for (auto key : level) {
                Path p = paths.at(key);
                for (size_t i = 0; i < generators; i++) {
                    Key out = key;
                    atoms[i].step.apply(out);
                    p.ids[d - 1] = i;
                    p.size = d;
                    if (paths.try_emplace(out, p).second && d < depth)
                        next.push_back(out);
                }
            }
            cerr << "depth " << d << " cumulative " << paths.size() << "\n";
            level.swap(next);
        }
        // Learn reversible contexts. Trying the same step twice must recover
        // the entire input. Exclude identities and duplicate encodings.
        for (size_t i = 0; i < atoms.size(); i++) {
            auto key = inputKey();
            atoms[i].step.apply(key);
            if (i >= generators) {
                Path p{{uint16_t(i)}, 1};
                if (auto it = paths.find(key); it == paths.end() || it->second.size > 1)
                    paths.insert_or_assign(key, p);
                continue;
            }
            if (key == inputKey() || paths.at(key).ids[0] != i)
                continue;
            atoms[i].step.apply(key);
            if (key == inputKey())
                wrappers.push_back(i);
        }
        cerr << "learned contexts:";
        for (int i : wrappers)
            cerr << atoms[i].stmt << ";";
        cerr << "\n";
    }
};

struct Node {
    Step step;
    bool join;
};
using Block = vector<Node>;
Block readBlock(string row) {
    for (auto &c : row)
        if (c == ':')
            c = ' ';
    istringstream in(row);
    Block b;
    string op, k;
    while (in >> op) {
        if (op == "/")
            b.push_back({{Barrier, 0}, false});
        else {
            if (!(in >> k))
                throw runtime_error("missing immediate");
            bool join = op.starts_with(',');
            if (join)
                op.erase(0, 1);
            if (join && (b.empty() || b.back().step.op == Barrier))
                throw runtime_error("bad join");
            b.push_back({parse(op, k), join});
        }
    }
    return b;
}

struct Plan {
    int misses = 0, cost = 0;
    size_t end = 0;
    const Path *path = nullptr;
    int wrap = -1;
};
void selectBlock(const Index &index, const Block &b, Plan *dp) {
    dp[b.size()] = {};
    for (size_t i = b.size(); i--;) {
        auto &best = dp[i];
        best = {dp[i + 1].misses + 1, dp[i + 1].cost, i + 1, nullptr};
        if (b[i].step.op == Barrier)
            continue;
        Key key = inputKey();
        for (size_t j = i; j < b.size() && j < i + 8 && (i == j || b[j].join); j++) {
            b[j].step.apply(key);
            auto it = index.paths.find(key);
            int wrap = -1;
            // If W is self-inverse and W(F(W(x))) = G(x), then W G W
            // implements F. Only misses pay for this second search.
            if (it == index.paths.end()) {
                for (int w : index.wrappers) {
                    auto alt = inputKey();
                    auto step = index.atoms[w].step;
                    step.apply(alt);
                    for (size_t k = i; k <= j; k++)
                        b[k].step.apply(alt);
                    step.apply(alt);
                    auto mid = index.paths.find(alt);
                    if (mid != index.paths.end() && (wrap < 0 || mid->second.size < it->second.size)) {
                        it = mid;
                        wrap = w;
                    }
                }
                if (wrap < 0)
                    continue;
            }
            const auto &tail = dp[j + 1];
            int cost = it->second.size + tail.cost + (wrap >= 0 ? 2 : 0);
            if (tail.misses < best.misses || (tail.misses == best.misses && cost < best.cost))
                best = {tail.misses, cost, j + 1, &it->second, wrap};
        }
    }
}

int main(int argc, char **argv) try {
    if (argc != 2)
        throw runtime_error("usage: select BASIS < blocks");
    ifstream in(argv[1]);

    vector<Block> blocks;
    size_t maxlen = 0;
    for (string row; getline(cin, row);) {
        blocks.push_back(readBlock(row));
        maxlen = max(maxlen, blocks.back().size());
    }
    if (blocks.empty())
        throw runtime_error("empty corpus");
    Index index(in);
    vector<Plan> dp(maxlen + 1);
    for (auto &b : blocks) {
        selectBlock(index, b, dp.data());
        for (size_t i = 0; i < b.size(); i = dp[i].end) {
            if (!dp[i].path) {
                cout << " /";
                continue;
            }
            auto &p = *dp[i].path;
            int w = dp[i].wrap;
            cout << " " << dp[i].end - i << ":" << p.size + (w >= 0 ? 2 : 0) << ":";
            if (w >= 0)
                cout << index.atoms[w].bytes;
            for (int j = 0; j < p.size; j++)
                cout << index.atoms[p.ids[j]].bytes;
            if (w >= 0)
                cout << index.atoms[w].bytes;
        }
        cout << "\n";
    }
    cout.flush();
    size_t rounds = max(size_t(1), 1000000 / blocks.size());
    auto start = chrono::steady_clock::now();
    size_t sum = 0;
    for (size_t r = 0; r < rounds; r++)
        for (auto &b : blocks) {
            selectBlock(index, b, dp.data());
            sum += dp[0].cost + dp[0].misses;
        }
    double ns = chrono::duration<double, nano>(chrono::steady_clock::now() - start).count();
    cerr << blocks.size() << " blocks, " << ns / (rounds * blocks.size()) << " ns/block, checksum "
         << sum << "\n";
} catch (const exception &e) {
    cerr << e.what() << "\n";
    return 1;
}
