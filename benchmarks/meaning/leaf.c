typedef unsigned long long U;
U update(U *p, U y) {
    U x = *p;
    if (x == y) return 31;
    *p = x * 7;
    return x + 3;
}
