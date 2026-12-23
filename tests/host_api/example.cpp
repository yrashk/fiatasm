// Host API and generator example in C++20 (docs/HOST_API.md).
//
// Demonstrates:
//   1. Normal engine API (fiat::assemble) with an in-memory reader lambda.
//   2. Generated model (--emit-code) with fiat::built::program and fiat::append_source.
//   3. Generated encoder (--emit-encoder) with regs::gpr, registered blocks,
//      a fluent higher-level instruction builder, and refusal reason inspection.
#include <fiat/built.hpp>
#include <fiat/engine.hpp>
#include "isa_enc.hpp"

#include <iostream>
#include <map>
#include <stdexcept>
#include <string>
#include <utility>
#include <variant>
#include <vector>

namespace fiat::generated {
extern const fiat::built::Image image;
}

class SourceBuilder {
 public:
  std::vector<std::string> &block(const std::string &name) {
    for (auto &[n, stmts] : blocks_)
      if (n == name) return stmts;
    blocks_.emplace_back(name, std::vector<std::string>{});
    return blocks_.back().second;
  }

  std::string render(const std::string &header = "") const {
    std::string out;
    if (!header.empty()) out += header + "\n";
    for (const auto &[name, stmts] : blocks_) {
      out += name + ":\n";
      for (const auto &s : stmts) out += "    " + s + "\n";
    }
    return out;
  }

 private:
  std::vector<std::pair<std::string, std::vector<std::string>>> blocks_;
};

static SourceBuilder build_source() {
  SourceBuilder b;
  b.block("entry") = {"prolog", "ldi r0, 10", "ldi r1, 0"};
  b.block("loop") = {"bz r0, done", "add_imm r1, r2, 3", "add_imm r0, r2, -1", "jr loop"};
  b.block("done") = {"mov r0, r1", "epilog"};
  return b;
}

class TypedBlockAssembler {
 public:
  using Gpr = fiat_encoder::regs::gpr;
  struct Prolog {};
  struct Epilog {};
  struct Ldi { Gpr d; std::int64_t imm; };
  struct Mov { Gpr d, s; };
  struct AddImm { Gpr d, tmp; std::int64_t imm; };
  struct Bz { Gpr s; std::string target; };
  struct Jr { std::string target; };
  using Op = std::variant<Prolog, Epilog, Ldi, Mov, AddImm, Bz, Jr>;

  class Block {
   public:
    explicit Block(std::vector<Op> &ops) : ops_(ops) {}
    Block &prolog() { ops_.emplace_back(Prolog{}); return *this; }
    Block &epilog() { ops_.emplace_back(Epilog{}); return *this; }
    Block &ldi(Gpr d, std::int64_t imm) { ops_.emplace_back(Ldi{d, imm}); return *this; }
    Block &mov(Gpr d, Gpr s) { ops_.emplace_back(Mov{d, s}); return *this; }
    Block &add_imm(Gpr d, Gpr tmp, std::int64_t imm) { ops_.emplace_back(AddImm{d, tmp, imm}); return *this; }
    Block &bz(Gpr s, std::string target) { ops_.emplace_back(Bz{s, std::move(target)}); return *this; }
    Block &jr(std::string target) { ops_.emplace_back(Jr{std::move(target)}); return *this; }
   private:
    std::vector<Op> &ops_;
  };

  Block block(const std::string &name) {
    for (auto &[n, ops] : blocks_)
      if (n == name) return Block(ops);
    blocks_.emplace_back(name, std::vector<Op>{});
    return Block(blocks_.back().second);
  }

  fiat_encoder::bytes assemble() const {
    std::map<std::string, std::int64_t> labels;
    for (const auto &[name, _] : blocks_) labels[name] = 0;
    for (int round = 0; round < 16; round++) {
      std::map<std::string, std::int64_t> next;
      fiat_encoder::bytes out;
      for (const auto &[name, ops] : blocks_) {
        next[name] = static_cast<std::int64_t>(out.size());
        for (const auto &op : ops) {
          auto at = static_cast<std::int64_t>(out.size());
          auto chunk = encode_op(op, at, labels);
          out.insert(out.end(), chunk.begin(), chunk.end());
        }
      }
      if (next == labels) return out;
      labels = std::move(next);
    }
    throw std::runtime_error("block layout did not settle");
  }

 private:
  static fiat_encoder::bytes encode_op(
      const Op &op, std::int64_t at, const std::map<std::string, std::int64_t> &labels) {
    return std::visit(
        fiat::overloaded{
            [](const Prolog &) { return fiat_encoder::prolog().value(); },
            [](const Epilog &) { return fiat_encoder::epilog().value(); },
            [](const Ldi &x) { return fiat_encoder::ldi_gpr_n(x.d, x.imm).value(); },
            [](const Mov &x) { return fiat_encoder::mov_gpr_gpr(x.d, x.s).value(); },
            [](const AddImm &x) {
              auto a = fiat_encoder::ldi_gpr_n(x.tmp, x.imm).value();
              auto b = fiat_encoder::add_gpr_gpr(x.d, x.tmp).value();
              a.insert(a.end(), b.begin(), b.end());
              return a;
            },
            [&](const Bz &x) { return fiat_encoder::bz_gpr_n(at, x.s, labels.at(x.target)).value(); },
            [&](const Jr &x) { return fiat_encoder::jr_n(at, labels.at(x.target)).value(); },
        },
        op);
  }

  std::vector<std::pair<std::string, std::vector<Op>>> blocks_;
};

static std::string to_hex(std::string_view s) {
  static constexpr char h[] = "0123456789abcdef";
  std::string out;
  out.reserve(s.size() * 2);
  for (unsigned char c : s) {
    out.push_back(h[c >> 4]);
    out.push_back(h[c & 15]);
  }
  return out;
}

static std::string to_hex(const fiat_encoder::bytes &b) {
  return to_hex(std::string_view(reinterpret_cast<const char *>(b.data()), b.size()));
}

int main(int argc, char **argv) {
  if (argc < 2) {
    std::cerr << "usage: example <isa.fi>\n";
    return 2;
  }
  using fiat_encoder::regs::gpr;
  auto builder = build_source();

  auto api_src = builder.render(std::string("include \"") + argv[1] + "\"");
  auto api_bytes = fiat::assemble("main.fi", {}, {}, [&](const std::string &p) -> std::optional<std::string> {
    return p == "main.fi" ? std::optional<std::string>(api_src) : fiat::read_file(p);
  });

  auto prog = fiat::built::program(fiat::generated::image);
  fiat::append_source(prog, "main.fi", builder.render());
  auto lastover = fiat::link_program(*prog.w, prog.over);
  auto model_bytes = fiat::run_program(*prog.w, prog.top, lastover);

  TypedBlockAssembler a;
  a.block("entry").prolog().ldi(gpr::r0, 10).ldi(gpr::r1, 0);
  a.block("loop")
      .bz(gpr::r0, "done")
      .add_imm(gpr::r1, gpr::r2, 3)
      .add_imm(gpr::r0, gpr::r2, -1)
      .jr("loop");
  a.block("done").mov(gpr::r0, gpr::r1).epilog();
  auto enc_bytes = a.assemble();

  std::string_view push_id;
  for (const auto &entry : fiat_encoder::by_id)
    if (entry.id.starts_with("push@")) { push_id = entry.id; break; }
  std::string_view args[] = {"sp"};
  auto why = fiat_encoder::why(push_id, 0, args).value_or("");

  std::cout << "api:" << to_hex(api_bytes) << "\n";
  std::cout << "model:" << to_hex(model_bytes) << "\n";
  std::cout << "encoder:" << to_hex(enc_bytes) << "\n";
  std::cout << "why:" << why << "\n";
  return 0;
}
