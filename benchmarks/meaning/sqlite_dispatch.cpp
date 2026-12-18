// Stream a Valgrind Lackey trace. The opcode is the index of the
// dispatch table load. Count only instructions inside sqlite3VdbeExec.
#include <cstdio>
#include <cstdlib>
#include <map>
#include <string>

struct Path {
  unsigned long visits = 0, instructions = 0, bytes = 0;
  std::map<unsigned long, unsigned long> sites;
  void record(unsigned long pc, int length) {
    ++instructions;
    if (!sites[pc]++)
      bytes += length;
  }
};

int main(int argc, char **argv) {
  if (argc != 6 && argc != 7) {
    std::fprintf(stderr, "usage: %s start size jump table width (hex) [event-file]\n", argv[0]);
    return 2;
  }
  auto arg = [&](int i) { return std::strtoul(argv[i], nullptr, 16); };
  auto start = arg(1), size = arg(2), jump = arg(3), table = arg(4), width = arg(5);
  if ((width != 4 && width != 8) || jump - start >= size)
    return 2;
  // The regional oracle compares the entire dispatch sequence. Keep
  // the original R72 attribution when no stream was requested.
  FILE *stream = argc == 7 ? std::fopen(argv[6], "wb") : nullptr;
  if (argc == 7 && !stream)
    return 2;
  Path total;
  std::map<unsigned, Path> paths;
  Path *current = nullptr, *pending = nullptr;
  unsigned opcode = 0, next = 0;
  unsigned long count = 0;
  auto finish = [&]() {
    if (stream && current && std::fprintf(stream, "%u %lu\n", opcode, count) < 0)
      std::exit(2);
    count = 0;
  };
  char line[256];
  while (std::fgets(line, sizeof line, stdin)) {
    if (line[0] == 'I') {
      char *end;
      auto pc = std::strtoul(line + 1, &end, 16);
      if (pc - start >= size || *end != ',')
        continue;
      int length = std::atoi(end + 1);
      if (stream && pc == start) {
        finish();
        current = pending = nullptr;
      }
      total.record(pc, length);
      if (current) {
        current->record(pc, length);
        ++count;
      }
      if (pc == jump) {
        finish();
        opcode = next;
        current = pending;
        pending = nullptr;
      }
    } else if (line[0] == ' ' && line[1] == 'L') {
      auto offset = std::strtoul(line + 2, nullptr, 16) - table;
      if (offset >= 185 * width || offset % width)
        continue;
      next = offset / width;
      auto &path = paths[offset / width];
      ++path.visits;
      // Clang loads an absolute address as part of the indirect jump.
      // Fiat reads a relative offset before the jump instruction.
      if (width == 8) {
        finish();
        opcode = next;
        current = &path;
      } else
        pending = &path;
    }
  }
  finish();
  if (stream && std::fclose(stream))
    return 2;
  if (argc == 7) {
    auto *sites = std::fopen((std::string(argv[6]) + ".pcs").c_str(), "w");
    if (!sites)
      return 2;
    for (auto &[op, path] : paths)
      for (auto [pc, hits] : path.sites)
        if (std::fprintf(sites, "%u %lu %lu\n", op, pc, hits) < 0)
          return 2;
    if (std::fclose(sites))
      return 2;
  }
  for (auto &[opcode, path] : paths)
    std::printf("%lu %u %lu %lu\n", path.visits, opcode, path.instructions, path.bytes);
  std::fprintf(stderr, "Interpreter instructions %lu, bytes %lu\n",
               total.instructions, total.bytes);
  return paths.empty() || !total.sites.count(jump) || std::ferror(stdin);
}
