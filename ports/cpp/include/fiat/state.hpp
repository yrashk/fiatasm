// fiat/state.hpp – execution state (SPEC 6-9): symbol values by round, ghosts, the output cursor.
//
// Layer: L2. One State per settle of one World; the model (fiat/model.hpp) stays as parsed.
// Invariants: a name is known in round R if decreed in R or R-1 (the ratchet reads last round's
// value until this round decrees one); a ghost register is known only within the round and flow
// that set it; ghost memory cells only within the round. Per-symbol state grows on access, so
// symbols interned while running (local names, floors, file names) need no bookkeeping.
// Diagnostics are collected, not thrown: a round may fail and a later one succeed.
#pragma once
#include <unordered_map>
#include <fiat/model.hpp>
#include <fiat/values.hpp>

namespace fiat {

struct SymState {
  Val val, old;            // this name's value and the one it replaced
  int64_t round = 0;       // when val was decreed
  RuleId rules;            // the newest program rule with this head, in round rround
  int64_t rround = 0;
  Val gval, glast;         // ghost register: value, set in round ground and flow gflow; last round's
  int64_t ground = 0, gflow = 0;
  int64_t floor = 0;       // a `^CELL.PATH` floor symbol: the arm index this rule site has ratcheted to
};
struct GhostCell { Val v, last; int64_t round = 0; };

class State {
 public:
  explicit State(World &w) : w_(w), syms_(w.syms.size()) {}

  // ---------------------------------------------------------------- round
  int64_t round = 0, flow = 0, ndecreed = 0, last_ndecreed = 0;
  bool changed = false, moved = false;
  std::vector<std::string> errs;
  // ---------------------------------------------------------------- output
  std::string out;
  int64_t pos = 0, org = 0;
  bool has_org = false;
  // ---------------------------------------------------------------- the top-level statement being run
  int64_t cell = 0, count = 0;   // its index, and the sites run so far at this rule depth
  SharedStr dyn = share_str({}); // the rule-site path under cell ("" at top level)
  RuleId under;                  // the rule whose arm is running (`next`)
  SymId scope;                   // the last top-level label, prefix of `.local` names
  Where wat;                     // where diagnostics point
  ShapeId shapes_head;           // the newest program shape this round

  [[nodiscard]] World &world() { return w_; }
  [[nodiscard]] SymId intern(std::string_view s) { return w_.sy(s); }
  [[nodiscard]] SymState &operator[](SymId s) {
    if (s.index() >= syms_.size()) [[unlikely]] syms_.resize(w_.syms.size());
    return syms_[s.index()];
  }
  [[nodiscard]] size_t nsyms() { syms_.resize(w_.syms.size()); return syms_.size(); }

  void err(const std::string &m) { errs.push_back(where_text(wat) + ": " + m); }
  void decree(SymId s, int64_t v, int64_t addr, SymId cls) {
    Val n{Val::Kind::Int, addr, v, nullptr, cls};
    SymState &y = (*this)[s];
    if (y.round == round) { err(w_.S(s).name + " decreed twice"); y.val = n; return; }
    y.old = y.round == round - 1 ? y.val : Val{};
    y.val = n;
    y.round = round;
    ndecreed++;
  }
  // A name's value as an expression sees it.
  [[nodiscard]] Val name(SymId s) {
    if (w_.S(s).ghost) return greg(s);
    const SymState &y = (*this)[s];
    return y.round && y.round >= round - 1 ? y.val : Val{};
  }
  [[nodiscard]] Val greg(SymId s) { const SymState &y = (*this)[s]; return y.ground == round && y.gflow == flow ? y.gval : Val{}; }
  [[nodiscard]] GhostCell &gcell(SymId s, int64_t i) { return cells_[CellKey{s, i}]; }   // creates it: fiat0 does
  [[nodiscard]] Val gmem(SymId s, int64_t i) { GhostCell &g = gcell(s, i); return g.round == round ? g.v : Val{}; }
  // Every ghost memory cell touched so far; the order is irrelevant (only `changed` is derived).
  template <class F> void each_cell(F &&f) { for (auto &[key, g] : cells_) f(g); }

  // file(PATH): its bytes, read once per settle; nullopt if unreadable.
  [[nodiscard]] const std::optional<SharedStr> &file(const std::string &f) {
    auto it = files_.find(f);
    if (it == files_.end()) {
      auto d = w_.ctx->read(f);
      it = files_.emplace(f, d ? std::optional(share_str(std::move(*d))) : std::nullopt).first;
    }
    return it->second;
  }

 private:
  struct CellKey {
    SymId s;
    int64_t i;
    bool operator==(const CellKey &) const = default;
  };
  struct CellHash { size_t operator()(const CellKey &k) const { return std::hash<int64_t>{}(wrap_mul(k.i, 1099511628211LL) ^ k.s.v); } };

  World &w_;
  std::vector<SymState> syms_;
  std::unordered_map<CellKey, GhostCell, CellHash> cells_;
  std::unordered_map<std::string, std::optional<SharedStr>> files_;
};

}  // namespace fiat
