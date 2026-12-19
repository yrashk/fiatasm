// Select from prefix productions on topologically numbered single-use forests.
#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>
using namespace std;

enum { Leaf, Literal, Add, Sub, Mul, And, Or, Xor, Shl, Lshr, Ashr, Count };
struct Term {
    int op;
    int64_t k;
};
Term term(const string &s) {
    static const string ops[] = {"r",  "",    "add", "sub",  "mul", "and",
                                 "or", "xor", "shl", "lshr", "ashr"};
    for (int i = 0; i < Count; i++)
        if (s == ops[i])
            return {i, 0};
    return {Literal, stoll(s)};
}
struct Rule {
    int id, cost, tied;
    vector<Term> prefix;
};
// Dispatch on both operand heads. A register pattern can match any
// non-literal subtree. Bucket collisions always go through exact matching.
constexpr int width = Count + 16;
using Grammar = array<vector<Rule>, Count * width * width>;
int tag(Term t) {
    return t.op == Literal ? Count + ((uint64_t(t.k) * 0x9e3779b97f4a7c15ULL) >> 60) : t.op;
}
int bucket(int root, int x, int y) { return (root * width + x) * width + y; }
void indexRule(Grammar &g, const Rule &rule) {
    auto &v = rule.prefix;
    size_t j = 1;
    for (int slots = 1; slots;)
        slots += v[j++].op >= Add ? 1 : -1;
    auto accepts = [](Term t, int k) { return t.op == Leaf ? k < Count : tag(t) == k; };
    for (int x = 0; x < width; x++)
        if (accepts(v[1], x))
            for (int y = 0; y < width; y++)
                if (accepts(v[j], y))
                    g[bucket(v[0].op, x, y)].push_back(rule);
}
struct Ref {
    int id = -1;
    int64_t k = 0;
};
struct Node {
    int op;
    Ref a, b;
    bool root = true;
};
using Block = vector<Node>;
struct Plan {
    int saved = 0, covered = 0, rule = -1;
    bool better(const Plan &p) const {
        return saved > p.saved || (saved == p.saved && covered > p.covered);
    }
};

bool match(const Block &b, const Plan *plans, Ref r, const Term *&t, Plan &score, int &tied) {
    auto pat = *t++;
    if (pat.op == Literal)
        return r.id == -2 && r.k == pat.k;
    if (pat.op == Leaf) {
        if (r.id == -2)
            return false;
        // A destructive read of a live-through value may need a copy.
        if ((tied & 1) && r.id == -1)
            score.saved -= 2;
        tied >>= 1;
        if (r.id >= 0) {
            score.saved += plans[r.id].saved;
            score.covered += plans[r.id].covered;
        }
        return true;
    }
    if (r.id < 0 || b[r.id].op != pat.op)
        return false;
    score.saved += 4;
    ++score.covered;
    auto &n = b[r.id];
    return match(b, plans, n.a, t, score, tied) && match(b, plans, n.b, t, score, tied);
}
int cover(const Grammar &g, const Block &b, Plan *p) {
    int checksum = 0;
    for (int i = 0; i < int(b.size()); i++) {
        auto &n = b[i];
        Plan best;
        for (auto child : {n.a, n.b})
            if (child.id >= 0) {
                best.saved += p[child.id].saved;
                best.covered += p[child.id].covered;
            }
        auto head = [&](Ref v) {
            return v.id >= 0 ? b[v.id].op : v.id == -2 ? tag({Literal, v.k}) : int(Leaf);
        };
        for (auto &rule : g[bucket(n.op, head(n.a), head(n.b))]) {
            auto t = rule.prefix.data();
            Plan candidate{-rule.cost, 0, rule.id};
            int tied = rule.tied;
            if (match(b, p, {i}, t, candidate, tied) && candidate.better(best))
                best = candidate;
        }
        p[i] = best;
        if (n.root)
            checksum += best.saved + best.covered;
    }
    return checksum;
}
int main() try {
    Grammar g;
    string line;
    int id = 0;
    while (getline(cin, line) && !line.empty()) {
        istringstream ss(line);
        Rule rule{id++, 4, 0, {}};
        if (ss.peek() == '!') {
            ss.get();
            if (!(ss >> rule.cost >> rule.tied) || rule.cost < 0 || rule.cost > 100 || rule.tied < 0 ||
                rule.tied > 7)
                throw runtime_error("bad cost");
        }
        int slots = 1;
        for (string tok; ss >> tok;) {
            if (slots == 0)
                throw runtime_error("trailing term");
            auto t = term(tok);
            slots += t.op >= Add ? 1 : -1;
            rule.prefix.push_back(t);
        }
        if (slots || rule.prefix.size() < 3 || rule.prefix.size() > 11)
            throw runtime_error("bad rule");
        indexRule(g, rule);
    }
    vector<Block> blocks;
    size_t maxNodes = 0;
    while (getline(cin, line)) {
        istringstream ss(line);
        Block b;
        auto ref = [&] {
            string s;
            if (!(ss >> s))
                throw runtime_error("missing operand");
            if (s == "r")
                return Ref{};
            if (s.front() != '@')
                return Ref{-2, stoll(s)};
            int j = stoi(s.substr(1));
            if (j < 0 || j >= int(b.size()) || !b[j].root)
                throw runtime_error("not a forest");
            b[j].root = false;
            return Ref{j};
        };
        for (string op; ss >> op;) {
            int kind = term(op).op;
            if (kind < Add)
                throw runtime_error("bad node");
            b.push_back({kind, ref(), ref()});
        }
        maxNodes = max(maxNodes, b.size());
        blocks.push_back(move(b));
    }
    if (blocks.empty())
        return 0;
    vector<Plan> p(maxNodes);
    for (auto &b : blocks) {
        cover(g, b, p.data());
        for (size_t i = 0; i < b.size(); i++)
            cout << p[i].rule << " ";
        cout << "\n";
    }
    cout.flush();
    size_t rounds = max(size_t(1), 1000000 / blocks.size()), sum = 0;
    auto start = chrono::steady_clock::now();
    for (size_t i = 0; i < rounds; i++)
        for (auto &b : blocks)
            sum += cover(g, b, p.data());
    double ns = chrono::duration<double, nano>(chrono::steady_clock::now() - start).count();
    cerr << blocks.size() << " eligible blocks " << ns / (blocks.size() * rounds)
         << " ns/block checksum " << sum << "\n";
} catch (const exception &e) {
    cerr << e.what() << "\n";
    return 1;
}
