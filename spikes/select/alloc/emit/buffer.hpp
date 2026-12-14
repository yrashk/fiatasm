#pragma once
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
inline U ashr(U x, unsigned n) { return U(bit_cast<I>(x) >> n); }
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
inline Bytes readbytes(istream &input = cin) {
    string s;
    input >> s;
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

template <class Emitter> int benchmark(Emitter &c, Buf &out) {
    int n;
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
    return 0;
}
