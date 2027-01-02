// fiat/model.hpp – the model (L1): what loading and parsing a program give, as plain data.
//
// Layer: L1. World holds the interned symbols, the node, rule and shape tables, and the extras
// (state/slice declarations and unattached meanings, SPEC 15). The canonical dump (fiat/dump.hpp),
// the code generator (fiat/codegen.hpp) and the engine (fiat/settle.hpp) all read it.
// Invariants: SymIds are dense and in first-intern order, keywords first, then "" (the empty
// scope); generated code relies on this order. Tables only grow; children are appended
// before their parent. Execution state lives in fiat/state.hpp, not here; the only links
// that change after parsing are the rule and shape chains (`older`, `over`, `overshapes`),
// set by link_program for overlays and rebuilt by each settle round for the program.
#pragma once
#include <string>
#include <unordered_map>
#include <variant>
#include <fiat/tokens.hpp>

namespace fiat {

// ------------------------------------------------------------------ symbols
struct Sym {
  std::string name;
  bool ghost = false;   // declared by a `ghost NAME` statement outside the captures in scope
  SharedStr ubytes;     // `use "path" as NAME`: the unit's image, for bytes(NAME)
  RuleId over;          // the newest overlay rule with this head (link_program)
};

// The interner: word -> dense SymId.
class Symbols {
 public:
  [[nodiscard]] SymId intern(std::string_view s) {
    if (auto i = tab_.find(s); i != tab_.end()) return i->second;
    SymId id = syms_.push(Sym{std::string(s), false, nullptr, {}});
    tab_.emplace(std::string(s), id);
    return id;
  }
  // The SymId of an interned word; absent (-1) if it never was.
  [[nodiscard]] SymId find(std::string_view s) const {
    auto i = tab_.find(s);
    return i == tab_.end() ? SymId{} : i->second;
  }
  [[nodiscard]] Sym &operator[](SymId s) { return syms_[s]; }
  [[nodiscard]] const Sym &operator[](SymId s) const { return syms_[s]; }
  [[nodiscard]] size_t size() const { return syms_.size(); }
  [[nodiscard]] auto begin() const { return syms_.begin(); }
  [[nodiscard]] auto end() const { return syms_.end(); }
  [[nodiscard]] auto ids() const { return syms_.ids(); }

 private:
  struct Hash {
    using is_transparent = void;
    size_t operator()(std::string_view s) const { return std::hash<std::string_view>{}(s); }
  };
  IdVec<SymId, Sym> syms_;
  std::unordered_map<std::string, SymId, Hash, std::equal_to<>> tab_;
};

// The words the engine knows, interned first and in this order (generated code depends on it).
struct Keywords {
  SymId end, else_, if_, rule, let, emit, fill, org, assert_, ghost, next, include, with, use, as, bytes,
    known, has, last, fits, len, file, arg, means, state, slice, empty, byteat;
  explicit Keywords(Symbols &s) {
    for (auto [p, w] : {std::pair{&end, "end"}, {&else_, "else"}, {&if_, "if"}, {&rule, "rule"}, {&let, "let"}, {&emit, "emit"},
                        {&fill, "fill"}, {&org, "org"}, {&assert_, "assert"}, {&ghost, "ghost"}, {&next, "next"},
                        {&include, "include"}, {&with, "with"}, {&use, "use"}, {&as, "as"}, {&bytes, "bytes"},
                        {&known, "known"}, {&has, "has"}, {&last, "last"}, {&fits, "fits"}, {&len, "len"}, {&file, "file"},
                        {&arg, "arg"}, {&means, "means"}, {&state, "state"}, {&slice, "slice"}, {&empty, ""}, {&byteat, "byteat"}})
      *p = s.intern(w);
  }
};

// ------------------------------------------------------------------ rules, shapes, nodes
// One pattern element: a literal token (the head, a quoted word, an operator) or a capture.
struct Pat { bool lit; Tok t; SymId cap; SymId cls; };
using Pattern = std::vector<Pat>;
// Annotations (SPEC 13): each the tokens of one `@word ...` line, `@` included, in source order.
// Inert and outside identity: a claim about a rule, arm or shape, not part of it.
using Notes = std::vector<Toks>;
struct Arm { Toks guard; std::vector<NodeId> body; Notes notes; };   // notes: on the arm's `|` line
// A meaning (SPEC 15): what a statement does, for tools; the engine never runs it. has_pat: a
// standalone meaning keyed by pat; otherwise it follows its rule. lines: its body, if/else/end included.
struct Meaning { bool has_pat = false; Pattern pat; std::vector<Toks> lines; Where w; };
using SharedMeaning = std::shared_ptr<const Meaning>;
struct Decl { std::string kind; Toks t; Where w; };           // a `state` or `slice` declaration (SPEC 15)
using Extra = std::variant<Decl, SharedMeaning>;
struct Rule {
  Pattern pat;
  std::vector<Arm> arms;
  RuleId older;         // next rule down its head's chain
  bool over = false;    // an overlay rule (SPEC 12)
  Where w;
  SharedMeaning means;
  Notes notes;          // on the rule's header line
  [[nodiscard]] SymId head() const { return std::get<Id>(pat[0].t.v).sym; }
};
struct Not { SymId has; Pattern pat; };   // `! has NAME` (has set) or `! PATTERN`
// A shape line: a statement pattern (no many), a gap NAME... LO, HI (hi >= 0) or a block NAME... (hi < 0).
struct SLine {
  SymId many;
  int64_t lo = 0, hi = 0;
  std::vector<Not> nots;   // model order: the reverse of source order
  Pattern pat;
  [[nodiscard]] bool is_stmt() const { return !many; }
  [[nodiscard]] bool is_gap() const { return many && hi >= 0; }
  [[nodiscard]] bool is_block() const { return many && hi < 0; }
};
struct Shape { std::vector<SLine> l; Toks guard; std::vector<NodeId> body; ShapeId older; Where w; Notes notes; };   // notes: on its `rule` line

struct StmtNode { SharedToks t; };
struct IfNode { SharedToks t; std::vector<NodeId> then, else_; };
struct RuleNode { RuleId r; };
struct ShapeNode { ShapeId s; };
// The variant index is the node kind in generated code (fiat/image.hpp): stmt, if, rule, shape.
struct Node { std::variant<StmtNode, IfNode, RuleNode, ShapeNode> v; Where w; };

// ------------------------------------------------------------------ the world
class Tracer;   // fiat/settle.hpp: the L3 query hook

class World {
 public:
  std::shared_ptr<Context> ctx;
  Symbols syms;
  Keywords k{syms};
  IdVec<NodeId, Node> nodes;
  IdVec<RuleId, Rule> rules;
  IdVec<ShapeId, Shape> shapes;
  std::vector<Extra> extras;   // state, slice and standalone or unattached meanings, in load order
  ShapeId overshapes;          // the newest overlay shape (link_program)
  Tracer *trace = nullptr;     // set only while answering a query (fiat/query.hpp)

  explicit World(std::shared_ptr<Context> c) : ctx(std::move(c)) {}
  [[nodiscard]] SymId sy(std::string_view s) { return syms.intern(s); }
  [[nodiscard]] Sym &S(SymId s) { return syms[s]; }
  [[nodiscard]] const Sym &S(SymId s) const { return syms[s]; }
  // NAME... names a run of statements (SPEC 5).
  [[nodiscard]] bool many(SymId s) const { const auto &n = syms[s].name; return n.size() > 3 && n.ends_with("..."); }
};

}  // namespace fiat
