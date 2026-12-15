// Owning C++20 syntax tree for whole functions. See docs/MEANING_API.md.
#pragma once
#include "../../../c/include/fiat/meaning.h"
#include <concepts>
#include <deque>
#include <stdexcept>
#include <string>
#include <utility>
#include <variant>
#include <vector>

namespace fiat::meaning {
struct Atom {
  std::variant<std::string, uint64_t> value;
  Atom(std::string s) : value(std::move(s)) {}
  Atom(const char *s) : Atom(std::string(s ? s : "")) {}
  template <std::integral T> Atom(T n) : value(uint64_t(n)) {
    if constexpr (std::signed_integral<T>)
      if (n < 0)
        throw std::invalid_argument("negative u64");
  }
};
struct Expr {
  Atom left;
  std::string op;
  Atom right{0};
  Expr(Atom a) : left(std::move(a)) {}
  Expr(std::string a) : Expr(Atom(std::move(a))) {}
  Expr(const char *s) : Expr(Atom(s)) {}
  template <std::integral T> Expr(T n) : Expr(Atom(n)) {}
};
inline Expr bin(Atom a, std::string op, Atom b) {
  if (op.empty())
    throw std::invalid_argument("empty operator");
  Expr e(std::move(a));
  e.op = std::move(op);
  e.right = std::move(b);
  return e;
}

enum class Type { u64, bytes };
struct Param {
  std::string name;
  Type type;
  Param(std::string s, Type t = Type::u64) : name(std::move(s)), type(t) {}
  Param(const char *s) : Param(std::string(s ? s : "")) {}
};
struct Statement {
  fp_m_kind kind;
  std::string target, source;
  Expr value{0};
  std::vector<Statement> body, otherwise;
  std::vector<std::string> args;
  uint64_t offset = 0;
  unsigned width = 0;
  bool disjoint = false;
  explicit Statement(fp_m_kind k) : kind(k) {}
};
struct Block {
  std::vector<Statement> statements;
  Block &append(Statement s) {
    statements.push_back(std::move(s));
    return *this;
  }
  Block &assign(std::string d, Expr e) {
    Statement s(FP_M_ASSIGN);
    s.target = std::move(d);
    s.value = std::move(e);
    return append(std::move(s));
  }
  Block &ret(Expr e) {
    Statement s(FP_M_RETURN);
    s.value = std::move(e);
    return append(std::move(s));
  }
  Block &if_else(Expr e, Block yes, Block no = {}) {
    Statement s(FP_M_IF);
    s.value = std::move(e);
    s.body = std::move(yes.statements);
    s.otherwise = std::move(no.statements);
    return append(std::move(s));
  }
  Block &while_do(Expr e, Block body) {
    Statement s(FP_M_WHILE);
    s.value = std::move(e);
    s.body = std::move(body.statements);
    return append(std::move(s));
  }
  Block &call(std::string d, std::string fn, std::vector<std::string> args) {
    Statement s(FP_M_CALL);
    s.target = std::move(d);
    s.source = std::move(fn);
    s.args = std::move(args);
    return append(std::move(s));
  }
  Block &load(std::string d, unsigned width, std::string p, uint64_t off) {
    Statement s(FP_M_LOAD);
    s.target = std::move(d);
    s.source = std::move(p);
    s.width = width;
    s.offset = off;
    return append(std::move(s));
  }
  Block &store(unsigned width, std::string p, uint64_t off, Atom value) {
    Statement s(FP_M_STORE);
    s.target = std::move(p);
    s.width = width;
    s.offset = off;
    s.value = std::move(value);
    return append(std::move(s));
  }
  Block &advance(std::string p, uint64_t n) {
    Statement s(FP_M_ADVANCE);
    s.target = std::move(p);
    s.offset = n;
    return append(std::move(s));
  }
  Block &map(std::string d, std::string src, std::string op = "", bool disjoint = false) {
    Statement s(FP_M_MAP);
    s.target = std::move(d);
    s.source = std::move(src);
    s.value.op = std::move(op);
    s.disjoint = disjoint;
    return append(std::move(s));
  }
};
struct Meaning {
  std::string name;
  std::vector<Param> params;
  Block body;
  Type result = Type::u64;
};
struct Program {
  std::vector<Meaning> functions;
  Program &add(Meaning f) {
    functions.push_back(std::move(f));
    return *this;
  }
  std::string source() const {
    if (functions.empty() || functions.size() > M_FUNCTIONS)
      throw std::invalid_argument("invalid function count");
    Storage storage;
    std::vector<fp_m_function> units(functions.size());
    for (size_t i = 0; i < functions.size(); ++i) {
      const auto &f = functions[i];
      auto &u = units[i];
      u.name = str(f.name);
      u.argc = f.params.size();
      if (u.argc > M_ARGS)
        throw std::invalid_argument("too many parameters");
      for (size_t j = 0; j < u.argc; ++j)
        u.params[j] = {str(f.params[j].name), f.params[j].type == Type::bytes};
      u.body = storage.view(f.body.statements, 0);
      u.returns_bytes = f.result == Type::bytes;
    }
    std::string text(65537, '\0');
    size_t n = fp_m_source({units.data(), units.size()}, text.data(), text.size());
    if (!n)
      throw std::invalid_argument("invalid meaning program");
    text.resize(n);
    return text;
  }
  std::string evaluate(const std::vector<std::string> &args) const {
    auto text = source();
    if (args.size() > M_ARGS)
      throw std::invalid_argument("too many arguments");
    std::vector<const char *> raw;
    for (auto &a : args)
      raw.push_back(str(a));
    uint64_t n = 0;
    std::vector<char> mapped(65539);
    if (m_eval(text.data(), int(args.size()), raw.data(), &n, mapped.data()))
      throw std::invalid_argument("invalid arguments or execution limit");
    return mapped[0] ? std::string(mapped.data()) : std::to_string(n);
  }

private:
  static const char *str(const std::string &s) {
    if (s.find('\0') != std::string::npos)
      throw std::invalid_argument("embedded NUL");
    return s.c_str();
  }
  static fp_m_atom atom(const Atom &a) {
    if (auto s = std::get_if<std::string>(&a.value))
      return {str(*s), 0};
    return {nullptr, std::get<uint64_t>(a.value)};
  }
  // Deque growth keeps every borrowed block alive until rendering finishes.
  struct Storage {
    std::deque<std::vector<fp_m_statement>> blocks;
    fp_m_block view(const std::vector<Statement> &nodes, unsigned depth) {
      if (nodes.empty())
        return {};
      if (depth > M_DEPTH)
        throw std::invalid_argument("nesting limit");
      auto &out = blocks.emplace_back(nodes.size());
      for (size_t i = 0; i < nodes.size(); ++i) {
        const auto &s = nodes[i];
        auto &t = out[i];
        t.kind = s.kind;
        t.target = str(s.target);
        t.source = str(s.source);
        t.value = {atom(s.value.left), s.value.op.empty() ? nullptr : str(s.value.op),
                   atom(s.value.right)};
        t.argc = s.args.size();
        if (t.argc > M_ARGS)
          throw std::invalid_argument("call arity");
        for (size_t j = 0; j < t.argc; j++)
          t.args[j] = str(s.args[j]);
        t.width = s.width;
        t.offset = s.offset;
        t.disjoint = s.disjoint;
        t.body = view(s.body, depth + 1);
        t.otherwise = view(s.otherwise, depth + 1);
      }
      return {out.data(), out.size()};
    }
  };
};
} // namespace fiat::meaning
