// Stream a Valgrind Lackey trace. The opcode is the index of the
// dispatch table load. Count only instructions inside sqlite3VdbeExec.
#include <cstdio>
#include <cstdlib>
#include <map>
#include <unordered_map>

struct Path {
  unsigned long visits = 0, instructions = 0, bytes = 0;
  std::unordered_map<unsigned long, int> sites;
  void record(unsigned long pc, int length) {
    ++instructions;
    if (sites.emplace(pc, length).second)
      bytes += length;
  }
};

int main(int argc, char **argv) {
  if (argc != 6) {
    std::fprintf(stderr, "usage: %s start size jump table width (hex)\n", argv[0]);
    return 2;
  }
  auto arg = [&](int i) { return std::strtoul(argv[i], nullptr, 16); };
  auto start = arg(1), size = arg(2), jump = arg(3), table = arg(4), width = arg(5);
  if ((width != 4 && width != 8) || jump - start >= size)
    return 2;
  Path total;
  std::map<unsigned, Path> paths;
  Path *current = nullptr, *pending = nullptr;
  char line[256];
  while (std::fgets(line, sizeof line, stdin)) {
    if (line[0] == 'I') {
      char *end;
      auto pc = std::strtoul(line + 1, &end, 16);
      if (pc - start >= size || *end != ',')
        continue;
      int length = std::atoi(end + 1);
      total.record(pc, length);
      if (current)
        current->record(pc, length);
      if (pc == jump) {
        current = pending;
        pending = nullptr;
      }
    } else if (line[0] == ' ' && line[1] == 'L') {
      auto offset = std::strtoul(line + 2, nullptr, 16) - table;
      if (offset >= 185 * width || offset % width)
        continue;
      auto &path = paths[offset / width];
      ++path.visits;
      // Clang loads an absolute address as part of the indirect jump.
      // Fiat reads a relative offset before the jump instruction.
      if (width == 8)
        current = &path;
      else
        pending = &path;
    }
  }
  for (auto &[opcode, path] : paths)
    std::printf("%lu %u %lu %lu\n", path.visits, opcode, path.instructions, path.bytes);
  std::fprintf(stderr, "Interpreter instructions %lu, bytes %lu\n",
               total.instructions, total.bytes);
  return paths.empty() || !total.sites.count(jump) || std::ferror(stdin);
}
