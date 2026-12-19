#include "backend.hpp"
#include <fstream>
int main(int argc, char **argv) try {
    cin.exceptions(ios::failbit | ios::badbit);
    Buf out;
    if (argc == 3 && string_view(argv[1]) == "--emit") {
        ifstream in(argv[2]);
        in.exceptions(ios::failbit | ios::badbit);
        Compiler c(in);
        vector<Node> block;
        int n;
        cin >> n;
        if (n < 1 || n > 256)
            throw invalid_argument("expected 1..256 nodes");
        block.resize(n);
        for (auto &v : block)
            cin >> v.kind >> v.k >> v.x >> v.y >> v.d;
        c.emit(out, block);
        cout.write(reinterpret_cast<const char *>(out.data.data()), out.n);
        return 0;
    }
    Compiler c(cin);
    c.joint = argc == 1;
    c.cache = c.joint || string_view(argv[1]) == "cached";
    return benchmark(c, out);
} catch (const exception &e) {
    cerr << e.what() << '\n';
    return 1;
}
