// fiat/loader.hpp – a source file to a flat line list: includes, `use` units, meanings (SPEC 10, 15).
// fiat0: load.
//
// Layer: L1. Reads through the World's Context reader only. `include` splices a file's lines in
// place; `use "path" as NAME` asks a UnitSource to build the unit (fiat/units.hpp) and adds
// `let NAME.EXPORT = V` lines. Annotations are checked and stacked onto the next line appended
// (Line::notes); a means, state, slice, include or use line drops them (docs/MODEL.md).
// Meanings and state/slice declarations never run (SPEC 15) but are kept for tools: a meaning
// with no pattern attaches to the closest preceding `rule NAME ...` header (only annotations,
// state/slice lines and the rule's own block may come between), else it goes to World::extras.
// A malformed standalone `means` pattern is dropped without error, as fiat0 skips it unread.
#pragma once
#include <fiat/lexer.hpp>
#include <fiat/parser.hpp>

namespace fiat {

// A built `use` unit: its image and its exports in bytewise name order (docs/MODEL.md).
struct Export { std::string name; std::optional<std::string> cls; int64_t v; };
struct Unit { SharedStr image; std::vector<Export> exports; };
template <class F> concept UnitSource = std::invocable<F, const std::string &, int> &&
  std::same_as<std::invoke_result_t<F, const std::string &, int>, Unit>;

template <UnitSource U> class Loader {
 public:
  Loader(World &w, U use) : w_(w), k_(w.k), use_(std::move(use)) {}

  // Append the lines of the file at path (depth: include nesting, at most 64).
  void load(const std::string &path, int depth) {
    auto d = w_.ctx->read(path);
    if (!d) die({}, "cannot read " + path);
    auto own = share_str(path);
    if (depth > 64) die({own, 1}, "include cycle");
    (void)w_.sy(path);   // fiat0 interns the path: SymIds depend on it
    int64_t md = 0, line = 0;   // md: if/end depth inside a `means` block being read
    // last: the rule header line an attached meaning would follow; rd: the depth of its block.
    std::optional<size_t> last;
    int64_t rd = 0;
    std::shared_ptr<Meaning> m;
    Notes pending;   // annotations waiting for the line they describe
    const std::string_view all(*d);
    for (size_t s = 0; s <= all.size();) {   // s past the end: the last line is read
      size_t q = all.find('\n', s);
      if (q == std::string_view::npos) q = all.size();
      Where w{own, ++line};
      auto tp = std::make_shared<const Toks>(lex(all.substr(s, q - s), w, [this](std::string_view x) { return w_.sy(x); }));
      const Toks &t = *tp;
      s = q + 1;
      if (t.empty()) continue;
      const SymId h = as<Id>(t[0]) ? as<Id>(t[0])->sym : SymId{};
      const auto arrow = find_op(t, Op::Arrow);
      if (md) {
        md += is_id(t[0], k_.if_) - is_id(t[0], k_.end);
        if (md) m->lines.push_back(t);
        continue;
      }
      if ((h == k_.means || h == k_.state || h == k_.slice) && !(t.size() == 2 && is_op(t[1], Op::Colon))) {
        pending.clear();   // the model keeps annotations on rules, arms and shapes only
        md = h == k_.means && (t.size() == 1 || is_op(t.back(), Op::Arrow));
        if (h != k_.means) {
          w_.extras.emplace_back(std::in_place_type<Decl>, w_.S(h).name, Toks(t.begin() + 1, t.end()), w);
          continue;
        }
        m = std::make_shared<Meaning>();
        m->w = w;
        if (arrow) {
          const size_t ai = *arrow;
          if (ai + 1 < t.size()) m->lines.emplace_back(t.begin() + static_cast<ptrdiff_t>(ai) + 1, t.end());
          if (ai > 1 && is<Id>(t[1])) {
            m->has_pat = true;
            m->pat = parse_pattern(std::span(t).subspan(1, ai - 1), w, w_.syms);
            w_.extras.emplace_back(m);
          }
        } else {
          if (t.size() > 1) m->lines.emplace_back(t.begin() + 1, t.end());
          if (last && !lines[*last].means) lines[*last].means = m;
          else w_.extras.emplace_back(m);   // follows no rule, or a rule that has one
        }
        last.reset();
        continue;
      }
      if (is_op(t[0], Op::At)) {
        if (t.size() < 2 || !is<Id>(t[1])) die(w, "an annotation is @word ...");
        pending.push_back(t);
        continue;
      }
      if (rd) {
        if (h == k_.if_ || (h == k_.rule && !arrow)) rd++;
        else if (h == k_.end) rd--;
      } else if (h == k_.rule && t.size() > 1) {
        last = lines.size();   // this line, pushed below
        rd = !arrow;
      } else last.reset();
      if (h == k_.include || h == k_.use) pending.clear();
      if (h == k_.include) {
        if (t.size() != 2 || !is<Str>(t[1])) die(w, "include \"path\"");
        load(resolve(path, *as<Str>(t[1])->s), depth + 1);
      } else if (h == k_.use && t.size() >= 2 && is<Str>(t[1])) {
        if (t.size() != 4 || !is_id(t[2], k_.as) || !is<Id>(t[3])) die(w, "use \"path\" as NAME");
        add_unit(use_(resolve(path, *as<Str>(t[1])->s), static_cast<int>(depth + 1)), as<Id>(t[3])->sym, w);
      } else lines.push_back(Line{std::move(tp), w, nullptr, std::exchange(pending, {})});
    }
    if (md) die({own, line}, "means without end");
  }

  std::vector<Line> lines;   // everything loaded so far, in order

 private:
  World &w_;
  const Keywords &k_;
  U use_;

  // bytes(NAME) and `let NAME.EXPORT [: CLASS] = V` for each export. fiat0: the tail of load_unit.
  void add_unit(const Unit &u, SymId prefix, const Where &w) {
    w_.S(prefix).ubytes = u.image;
    for (const Export &e : u.exports) {
      Toks ts{{Id{k_.let}}, {Id{w_.sy(w_.S(prefix).name + "." + e.name)}}};
      if (e.cls) { ts.push_back({Op::Colon}); ts.push_back({Id{w_.sy(*e.cls)}}); }
      ts.push_back({Op::Eq});
      ts.push_back({Num{e.v}});
      lines.push_back(Line{std::make_shared<const Toks>(std::move(ts)), w, nullptr});
    }
  }
};

}  // namespace fiat
