// Register encodings and local control transfers for the ELF backend.
#pragma once
#include "fm/register_forms.h"
#include "llvm_elf.h"
#include "llvm_compact.h"
#include "llvm_layout.h"
#include "llvm_post.h"
#include <array>
struct Native : Object {
  int sp, ret, tmp, addr;
  std::vector<int> args, saved;
  std::vector<size_t> locations;
  struct Fix {
    size_t pos;
    unsigned id;
    uint32_t opcode;
  };
  std::vector<Fix> fixes;
  unsigned fresh() {
    locations.push_back(SIZE_MAX);
    return locations.size() - 1;
  }
  size_t stackEnd = SIZE_MAX;
  int stackOffset = 0, stackReg = 0;
  unsigned bypasses = 0;
  void bind(unsigned id) {
    values.end = postEnd = stackEnd = SIZE_MAX;
    locations.at(id) = code.size();
  }
  void jump(unsigned id, int cc = -1) {
    if (x) {
      if (cc < 0)
        byte(0xe9);
      else {
        byte(15);
        byte(0x80 + cc);
      }
    }
    fixes.push_back({code.size(), id,
                     x        ? 0u
                     : r      ? 0x6fu
                     : cc < 0 ? 0x14000000u
                              : 0x54000000u | unsigned(cc)});
    word(0);
  }
  struct TableEntry {
    size_t pos, base;
    unsigned id;
  };
  std::vector<TableEntry> entries;
  // Input is a zero-extended index minus the lowest key. An unsigned
  // bound rejects both underflow and overflow before reading any entry.
  void dispatch(ArrayRef<unsigned> ids, unsigned other, int index) {
    if (!x)
      imm(args[1], ids.size());
    if (x) {
      // The table has at most 4096 entries. Compare the full index
      // so negative and out-of-range keys still take the default edge.
      rex(7, index);
      byte(ids.size() <= 127 ? 0x83 : 0x81);
      mod(7, index);
      if (ids.size() <= 127)
        byte(ids.size());
      else
        word(ids.size());
      jump(other, 3);
      byte(0x48);
      byte(0x8d);
      byte(0x35);
      word(9);          // lea rsi,[rip+9]
      rex(args[0], args[1], true, false, index);
      byte(0x63); // movsxd rdi,[rsi+index*4]
      mem(args[0], args[1], 0, index, 2);
      byte(0x48);
      byte(0x01);
      byte(0xf7); // add rdi,rsi
      byte(0xff);
      byte(0xe7); // jmp rdi
    } else if (a) {
      word(0xeb01001f); // cmp x0,x1
      jump(other, 2);
      word(0x10000081); // adr x1,.+16
      word(0xb8a07820); // ldrsw x0,[x1,x0,lsl #2]
      word(0x8b000020); // add x0,x1,x0
      word(0xd61f0000); // br x0
    } else {
      word(0x00b56463); // bltu a0,a1,.+8
      jump(other);
      word(0x597);      // auipc a1,0
      word(0x251513);   // slli a0,a0,2
      word(0xb50533);   // add a0,a0,a1
      word(0x01852503); // lw a0,24(a0)
      word(0xb50533);   // add a0,a0,a1
      word(0x50067);    // jr a0
    }
    size_t base = code.size() - (r ? 24 : 0);
    for (auto id : ids) {
      entries.push_back({code.size(), base, id});
      word(0);
    }
  }
  // Shorten only branches that fit before other instructions shrink.
  // Offsets in cuts refer to the original function. Every intervening
  // cut can only reduce the distance between a branch and its target.
  struct LayoutStart {
    size_t label, fix, entry, rel;
  };
  LayoutStart layoutStart() const {
    return {locations.size(), fixes.size(), entries.size(), rels.size()};
  }
  // Each site reserves its largest encoding before branch shortening.
  // The final pass only removes bytes, preserving every short displacement.
  struct LayoutSite {
    size_t pos;
    LayoutChoice choice; // zero opcode reserves a loop alignment gap
    unsigned char rex, modrm, weight;
    unsigned char previous[16], length[16];
    unsigned char selected = 0;
  };
  SmallVector<LayoutSite, 16> sites;
  bool useLayout = true;
  unsigned alignedLoops = 0, padBytes = 0, padInsns = 0;
  unsigned choices = 0, criticalChoices = 0, directChoices = 0;
  void reserveLoop() {
    sites.push_back({code.size(), {}, 0, 0, 0, {}, {}});
    code.append(15, char(0x90));
  }
  void reserveShift(LayoutChoice plan, int d, int s, bool critical) {
    unsigned char rex = 72 | (d >> 3) << 2 | (s >> 3);
    unsigned char modrm = 192 | ((d & 7) << 3) | (s & 7);
    sites.push_back({code.size(), plan, rex, modrm,
                     static_cast<unsigned char>(critical ? 6 : 2), {}, {}});
    ++choices;
    criticalChoices += critical;
  }
  using Cuts = SmallVector<std::pair<size_t, size_t>, 32>;
  void remapLayout(LayoutStart begin, const Cuts &cuts, bool afterBranches) {
    auto remap = [&](size_t &pos) {
      auto it = std::upper_bound(cuts.begin(), cuts.end(), pos,
                                 [](size_t p, auto cut) { return p < cut.first; });
      if (it != cuts.begin())
        pos -= std::prev(it)->second;
    };
    for (size_t i = begin.label; i < locations.size(); ++i)
      if (locations[i] != SIZE_MAX)
        remap(locations[i]);
    for (size_t i = begin.rel; i < rels.size(); ++i)
      remap(rels[i].offset);
    for (size_t i = begin.entry; i < entries.size(); ++i) {
      remap(entries[i].pos);
      remap(entries[i].base);
    }
    if (afterBranches) {
      for (auto &site : sites)
        remap(site.pos);
    } else {
      for (size_t i = begin.fix; i < fixes.size(); ++i)
        remap(fixes[i].pos);
    }
  }
  void finishLayout(LayoutStart begin) {
    if (sites.empty())
      return;
    // State is the number of removed bytes modulo the fetch window.
    // Intervening fixed-length instructions are included in site.pos.
    constexpr uint64_t inf = UINT64_MAX;
    std::array<uint64_t, 16> score;
    score.fill(inf);
    score[0] = 0;
    for (auto &site : sites) {
      std::array<uint64_t, 16> next;
      next.fill(inf);
      auto p = site.choice;
      unsigned reserved = p.opcode ? 7 : 15;
      for (unsigned r = 0; r < 16; ++r) {
        if (score[r] == inf)
          continue;
        unsigned at = (site.pos - r) & 15;
        auto add = [&](unsigned len, unsigned cost) {
          unsigned dst = (r + reserved - len) & 15;
          uint64_t value = score[r] + len + cost;
          if (value < next[dst]) {
            next[dst] = value;
            site.previous[dst] = r;
            site.length[dst] = len;
          }
        };
        if (!p.opcode) {
          unsigned pad = (-at) & 15;
          add(pad, 4 * layoutPad[pad].cost);
        } else {
          // A boundary between the MOV and shift splits neither instruction.
          unsigned split = at + 3 > 16 || ((at + 3) & 15) + 4 > 16;
          add(7, site.weight * p.delay + 4 * (p.work + split));
          add(4, site.weight * p.altDelay + 4 * (p.altWork + (at + 4 > 16)));
        }
      }
      score = next;
    }
    unsigned state = std::min_element(score.begin(), score.end()) - score.begin();
    for (auto &site : llvm::reverse(sites)) {
      site.selected = site.length[state];
      state = site.previous[state];
    }
    Cuts cuts;
    size_t removed = 0, cursor = 0;
    for (auto &site : sites) {
      size_t pos = site.pos;
      unsigned len = site.selected;
      unsigned reserved = site.choice.opcode ? 7 : 15;
      require(pos >= cursor && pos + reserved <= code.size(), "invalid layout site");
      if (removed)
        memmove(code.data() + cursor - removed, code.data() + cursor, pos - cursor);
      char *out = code.data() + pos - removed;
      if (!site.choice.opcode) {
        require(((pos - removed + len) & 15) == 0, "unaligned loop");
        memcpy(out, layoutPad[len].bytes, len);
        ++alignedLoops;
        padBytes += len;
        padInsns += layoutPad[len].count;
      } else if (len == 4) {
        out[0] = site.rex;
        out[1] = site.choice.opcode;
        out[2] = site.modrm;
        out[3] = site.choice.imm;
        ++directChoices;
      } else {
        memmove(out, code.data() + pos, len);
      }
      cursor = pos + reserved;
      if (len < reserved) {
        removed += reserved - len;
        cuts.emplace_back(cursor, removed);
      }
    }
    if (removed) {
      memmove(code.data() + cursor - removed, code.data() + cursor, code.size() - cursor);
      code.resize(code.size() - removed);
      remapLayout(begin, cuts, false);
    }
    sites.clear();
  }
  unsigned shortened = 0;
  void compact(LayoutStart begin) {
    if (!x)
      return;
    Cuts cuts;
    size_t removed = 0, cursor = 0;
    for (size_t j = begin.fix; j < fixes.size(); ++j) {
      auto &f = fixes[j];
      auto to = locations.at(f.id);
      require(to != SIZE_MAX, "unbound x64 branch");
      size_t end = f.pos + 4;
      unsigned op = uint8_t(code[f.pos - 1]);
      bool cond = op != 0xe9;
      size_t from = f.pos - (cond ? 2 : 1);
      int64_t distance = int64_t(to) - int64_t(to < from ? from + 2 : end);
      f.pos -= removed;
      if (!isInt<8>(distance))
        continue;
      if (removed)
        memmove(code.data() + cursor - removed, code.data() + cursor, from - cursor);
      code[from - removed] = char(cond ? 0x70 + (op & 15) : 0xeb);
      f.pos = from - removed + 1;
      f.opcode = 1;
      removed += end - from - 2;
      cursor = end;
      cuts.emplace_back(end, removed);
      ++shortened;
    }
    if (!removed)
      return;
    memmove(code.data() + cursor - removed, code.data() + cursor, code.size() - cursor);
    code.resize(code.size() - removed);
    remapLayout(begin, cuts, true);
  }
  void resolve() {
    for (auto [pos, base, id] : entries) {
      require(locations.at(id) != SIZE_MAX, "unbound switch target");
      int64_t delta = int64_t(locations[id]) - int64_t(base);
      require(isInt<32>(delta), "long switch displacement");
      int32_t rel = delta;
      memcpy(&code[pos], &rel, 4);
    }
    for (auto [pos, id, op] : fixes) {
      require(locations.at(id) != SIZE_MAX, "unbound branch");
      int64_t delta = int64_t(locations[id]) - int64_t(pos);
      uint32_t v = delta;
      if (x) {
        if (op) {
          require(isInt<8>(delta - 1), "short x64 branch overflow");
          code[pos] = char(delta - 1);
          continue;
        }
        require(isInt<32>(delta - 4), "long x64 branch");
        v -= 4;
      } else if (a) {
        bool cond = op >> 30;
        require(delta % 4 == 0 && (cond ? isInt<21>(delta) : isInt<28>(delta)),
                "long arm branch");
        v = op | (cond ? ((v >> 2) & 0x7ffff) << 5 : (v >> 2) & 0x3ffffff);
      } else {
        require(delta % 4 == 0 && isInt<21>(delta), "long rv branch");
        v = op | ((v & 0x100000) << 11) | ((v & 0x7fe) << 20) |
            ((v & 0x800) << 9) | (v & 0xff000);
      }
      memcpy(&code[pos], &v, 4);
    }
  }
  void rex(int reg, int base, bool wide = true, bool force = false,
           int index = 0) {
    unsigned b = 0x40 | (wide ? 8 : 0) | ((reg >> 3) << 2) | (base >> 3) |
                 ((index >> 3) << 1);
    if (b != 0x40 || force)
      byte(b);
  }
  void mod(int reg, int rm) { byte(0xc0 | ((reg & 7) << 3) | (rm & 7)); }
  void mem(int reg, int base, int n, int index = -1, int scale = 0) {
    int mode = !n && (base & 7) != 5 ? 0 : isInt<8>(n) ? 1 : 2;
    if (index >= 0) {
      byte((mode << 6) | ((reg & 7) << 3) | 4);
      byte((scale << 6) | ((index & 7) << 3) | (base & 7));
    } else {
      byte((mode << 6) | ((reg & 7) << 3) | (base & 7));
      if ((base & 7) == 4)
        byte(0x24);
    }
    if (mode == 1)
      byte(n);
    if (mode == 2)
      word(n);
  }
  // Only the last typed register write or private reload can be replaced.
  // An untracked byte, a new label or a function boundary ends the window.
  size_t postEnd = SIZE_MAX, postStart = 0;
  int postDst = 0, postSrc = 0, postOp = 0;
  unsigned postPairs = 0, postLoads = 0, postCopies = 0;
  // An origin names an arbitrary 64-bit value. The low three bits select
  // a proven register view. Apply the displacement after the view.
  bool blockValues = false;
  bool timedValues = false;
  unsigned rebuiltLoads = 0, earlier = 0, declined = 0;
  struct Number {
    uint64_t origin, delta;
    unsigned ready = 0; // Distance from this origin, never a global clock.
    bool operator==(const Number &v) const {
      return origin == v.origin && delta == v.delta;
    }
  };
  struct Values {
    size_t end = SIZE_MAX;
    uint64_t next = 0;
    unsigned live = 0, valid = 0;
    Number regs[16]{}, slots[16]{};
    int offsets[16]{};

    void enter(size_t at) {
      if (end != at) {
        live = valid = 0;
        next = 0;
        end = at;
      }
    }
    Number unknown(unsigned view = 0) { return {((++next) << 3) | view, 0}; }
    void set(int d, Number v) {
      regs[d] = v;
      live |= 1u << d;
    }
    Number read(int s) {
      if (!(live & (1u << s)))
        set(s, unknown());
      return regs[s];
    }
    int find(Number v, int d) const {
      if ((live & (1u << d)) && regs[d] == v)
        return d;
      for (unsigned bits = live; bits; bits &= bits - 1) {
        int r = std::countr_zero(bits);
        if (regs[r] == v)
          return r;
      }
      return -1;
    }
    Number apply(Number v, int op) {
      if (!op)
        return v;
      if (v.delta)
        return unknown(op);
      int composed = postPair[v.origin & 7][op];
      return composed < 0 ? unknown(op) : Number{(v.origin & ~7ULL) | unsigned(composed), 0};
    }
  } values;
  unsigned valueSkips = 0, valueCopies = 0, valueSlots = 0, valueAddresses = 0;

  // Find the earliest equivalent name, keeping the destination on ties.
  int available(Number v, int d) {
    int s = values.find(v, d);
    if (!timedValues || s < 0)
      return s;
    int best = s;
    for (unsigned bits = values.live; bits; bits &= bits - 1) {
      int r = std::countr_zero(bits);
      if (values.regs[r] == v && values.regs[r].ready < values.regs[best].ready)
        best = r;
    }
    if (values.regs[best].ready + (best == d ? 0 : postLatency[0]) > v.ready) {
      ++declined;
      return -1;
    }
    earlier += best != s;
    return best;
  }

  // Try all surviving views of the slot's origin. A single cheaper
  // operation may recover the value even if its last copy was killed.
  bool rebuild(int d, Number v) {
    int src = -1, op = -1, disp = 0;
    unsigned limit = v.ready;
    for (unsigned bits = values.live; bits; bits &= bits - 1) {
      int r = std::countr_zero(bits);
      auto base = values.regs[r];
      if ((base.origin >> 3) != (v.origin >> 3))
        continue;
      auto consider = [&](int k, int n) {
        unsigned ready = base.ready + postLatency[k];
        if ((postReloadMask & (1u << k)) && ready < limit) {
          limit = ready;
          src = r;
          op = k;
          disp = n;
        }
      };
      int64_t diff = int64_t(v.delta - base.delta);
      if (postAddress && base.origin == v.origin && isInt<32>(diff))
        consider(7, int(diff));
      if (!base.delta && !v.delta)
        for (int k = 1; k < 7; ++k)
          if (postPair[base.origin & 7][k] == int(v.origin & 7))
            consider(k, 0);
    }
    if (src < 0)
      return false;
    ++rebuiltLoads;
    if (op == 7)
      offset(d, src, disp);
    else
      physical(d, src, op);
    return true;
  }

  void physical(int d, int s, int op) {
    if (!blockValues)
      return rawPhysical(d, s, op);
    values.enter(code.size());
    auto src = values.read(s);
    auto result = values.apply(src, op);
    // Keep the adjacent contraction first. It can remove the original
    // write as well, whereas value reuse can only remove the second.
    if (postEnd != code.size() || postDst != s) {
      if ((values.live & (1u << d)) && values.regs[d] == result &&
          (!timedValues || values.regs[d].ready <= src.ready + postLatency[op])) {
        ++valueSkips;
        return;
      }
      if (op && !src.delta && (postIdentity[src.origin & 7] & (1u << op))) {
        op = 0;
        ++valueCopies;
      }
    }
    if (timedValues && (src.origin >> 3) == (result.origin >> 3))
      result.ready = src.ready + postLatency[op];
    rawPhysical(d, s, op);
    values.set(d, result);
    values.end = d == sp ? SIZE_MAX : code.size();
  }
  void rawPhysical(int d, int s, int op) {
    if (postEnd == code.size() && s == postDst) {
      if (!op && !postOp && d == postSrc) {
        ++postCopies; // The copy back would restore the unchanged source.
        return;
      }
      if (d == s && postOp < 0 && postRead[op].opcode) {
        auto plan = postRead[op];
        code.resize(postStart);
        postEnd = stackEnd = SIZE_MAX;
        rex(d, sp, plan.wide);
        if (plan.opcode > 255)
          byte(plan.opcode >> 8);
        byte(plan.opcode);
        mem(d, sp, stackOffset);
        ++postLoads;
        return;
      }
      if (d == s && postOp >= 0 && postPair[postOp][op] >= 0) {
        op = postPair[postOp][op];
        s = postSrc;
        code.resize(postStart);
        stackEnd = SIZE_MAX;
        ++postPairs;
      }
    }
    bool keep = stackEnd == code.size() && d != stackReg && d != sp;
    postStart = code.size();
    postDst = d;
    postSrc = s;
    postOp = op;
    if (op == 0 || op == 3) {
      rex(s, d, op == 0);
      byte(0x89);
      mod(s, d);
    } else {
      rex(d, s, op >= 4, op == 1 && s >= 4);
      if (op == 6)
        byte(0x63);
      else {
        byte(15);
        byte(op < 4 ? 0xb5 + op : 0xba + op);
      }
      mod(d, s);
    }
    postEnd = code.size();
    if (keep)
      stackEnd = postEnd;
  }
  void mov(int d, int s) {
    if (d == s)
      return;
    if (x)
      physical(d, s, 0);
    else
      word(a ? 0xaa0003e0 | (s << 16) | d : 0x13 | (s << 15) | (d << 7));
  }
  unsigned clears = 0, products = 0;
  // Immediate materialization occurs before flag producers. No branch
  // or conditional move consumes incoming arithmetic flags here.
  void imm(int d, int64_t n) {
    if (x && blockValues) {
      values.enter(code.size());
      values.set(d, values.unknown());
      rawImm(d, n);
      values.end = d == sp ? SIZE_MAX : code.size();
    } else
      rawImm(d, n);
  }
  void rawImm(int d, int64_t n) {
    uint64_t v = n;
    if (x) {
      if (!v) {
        rex(d, d, false);
        byte(clear32);
        mod(d, d);
        ++clears;
        return;
      }
      if (v > UINT32_MAX && isInt<32>(n)) {
        rex(0, d);
        byte(0xc7);
        mod(0, d);
        word(v);
        return;
      }
      rex(0, d, v > UINT32_MAX);
      byte(0xb8 + (d & 7));
      word(v);
      if (v > UINT32_MAX)
        word(v >> 32);
    } else if (a) {
      for (int k = 0; k < 4; k++, v >>= 16)
        if (!k || (v & 65535))
          word((k ? 0xf2800000 : 0xd2800000) | (k << 21) | ((v & 65535) << 5) |
               d);
    } else {
      bool more = !isInt<12>(n);
      if (more) {
        imm(d, (n >> 12) + ((v >> 11) & 1));
        word(0xc01013 | (d << 15) | (d << 7));
      }
      if (!more || (v & 4095))
        word(0x13 | (v << 20) | ((more ? d : 0) << 15) | (d << 7));
    }
  }
  unsigned machine() const { return x ? 0 : a ? 1 : 2; }
  bool alu(unsigned op, int d, int lhs, int rhs, bool literal = false,
           uint64_t value = 0, bool narrow = false) {
    unsigned char bytes[4];
    unsigned len =
        fm_register_form(machine(), op, d, lhs, rhs, literal, value, bytes);
    if (!len)
      return false;
    if (x) {
      require(literal || d != rhs || lhs == d, "destructive operand overlap");
      mov(d, lhs);
      if (blockValues) {
        values.enter(code.size());
        values.set(d, values.unknown(narrow ? 3 : 0));
        values.end = d == sp ? SIZE_MAX : code.size() + len;
      }
      if (narrow)
        bytes[0] &= ~8; // 32-bit writes clear the high half.
    }
    code.append(reinterpret_cast<const char *>(bytes), len);
    return true;
  }
  void offset(int d, int base, int n) {
    if (x) {
      if (!blockValues) {
        rex(d, base);
        byte(0x8d);
        return mem(d, base, n);
      }
      values.enter(code.size());
      auto v = values.read(base);
      v.delta += uint64_t(n);
      if (timedValues)
        v.ready += postLatency[7];
      if (postAddress && d != sp) {
        int s = available(v, d);
        if (s >= 0) {
          ++valueAddresses;
          return mov(d, s);
        }
      }
      rex(d, base);
      byte(0x8d);
      mem(d, base, n);
      values.set(d, postAddress ? v : values.unknown());
      values.end = d == sp ? SIZE_MAX : code.size();
    } else if (a && n > -4096 && n < 4096)
      word((n < 0 ? 0xd1000000 : 0x91000000) | (std::abs(n) << 10) |
           (base << 5) | d);
    else if (r && isInt<12>(n))
      word(0x13 | (unsigned(n) << 20) | (base << 15) | (d << 7));
    else {
      imm(addr, n);
      if (a && base == sp)
        word(0x8b206000 | (addr << 16) | (base << 5) | d);
      else
        alu(0, d, base, addr);
    }
  }
  void access(bool store, unsigned w, int reg, int base, int n = 0,
              int index = -1, int scale = 0) {
    if (x && blockValues) {
      values.enter(code.size());
      if (store)
        values.valid = 0; // An arbitrary store could alias a slot.
      else
        values.set(reg, values.unknown(w <= 8 ? 1 : w == 16 ? 2 : w == 32 ? 3 : 0));
    }
    rawAccess(store, w, reg, base, n, index, scale);
    if (x && blockValues)
      values.end = !store && reg == sp ? SIZE_MAX : code.size();
  }
  void rawAccess(bool store, unsigned w, int reg, int base, int n,
                 int index = -1, int scale = 0) {
    unsigned i = w <= 8 ? 0 : w == 16 ? 1 : w == 32 ? 2 : w == 64 ? 3 : 4;
    require(i < 4, "unsupported memory width");
    if (x) {
      bool keep = !store && stackEnd == code.size() && reg != stackReg && reg != sp;
      if (store && i == 1)
        byte(0x66);
      rex(reg, base, i == 3, store && !i && reg >= 4, std::max(0, index));
      if (!store && i < 2) {
        byte(15);
        byte(0xb6 + i);
      } else
        byte(store ? (i ? 0x89 : 0x88) : 0x8b);
      mem(reg, base, n, index, scale);
      if (keep)
        stackEnd = code.size();
    } else if (a)
      word(0x39000000 | (i << 30) | (store ? 0 : 0x400000) | ((n >> i) << 10) |
           (base << 5) | reg);
    else if (store)
      word(0x23 | ((n & 31) << 7) | (i << 12) | (base << 15) | (reg << 20) |
           (unsigned(n >> 5) << 25));
    else
      word(3 | (reg << 7) | ((i == 3 ? 3 : i + 4) << 12) | (base << 15) |
           (unsigned(n) << 20));
  }
  void stack(int reg, int n, bool store = false) {
    // Only known disjoint register writes and reads can carry the
    // previous slot fact forward. bind invalidates it even at zero distance.
    if (!store && stackEnd == code.size() && stackOffset == n) {
      ++bypasses;
      return mov(reg, stackReg);
    }
    if (x && blockValues) {
      values.enter(code.size());
      // Cache only aligned full slots. Check the complete offset on
      // every hit and forget all slots on a potentially overlapping write.
      unsigned k = (unsigned(n) >> 3) & 15;
      bool hit = (values.valid & (1u << k)) && values.offsets[k] == n;
      Number v = store ? values.read(reg) : hit ? values.slots[k] : values.unknown();
      if (!store && hit) {
        if (timedValues)
          v.ready += postLatency[8];
        int s = available(v, reg);
        if (s >= 0) {
          ++valueSlots;
          return mov(reg, s);
        }
        if (timedValues && reg != sp && rebuild(reg, v))
          return;
      }
      if (store && (n & 7))
        values.valid = 0;
      if (!(n & 7) && (store || !hit)) {
        values.valid |= 1u << k;
        values.offsets[k] = n;
        values.slots[k] = v;
      }
      if (!store)
        values.set(reg, v);
    }
    stackOffset = n;
    int base = sp;
    if (!x && n >= (a ? 32768 : 2048)) {
      require(reg != addr, "stack scratch overlap");
      offset(addr, sp, n);
      base = addr;
      n = 0;
    }
    size_t start = code.size();
    rawAccess(store, 64, reg, base, n);
    if (x && blockValues)
      values.end = reg == sp ? SIZE_MAX : code.size();
    if (x && !store && reg != sp) {
      postStart = start;
      postEnd = code.size();
      postDst = reg;
      postOp = -1;
    }
    stackReg = reg;
    stackEnd = reg == sp || (r && !reg) ? SIZE_MAX : code.size();
  }
  // mode 0/1/2: left, logical right, arithmetic right.
  void shift(int d, int s, unsigned n, int mode, bool narrow = false) {
    if (!n)
      return mov(d, s);
    if (x) {
      mov(d, s);
      if (blockValues) {
        values.enter(code.size());
        values.set(d, values.unknown());
      }
      rex(0, d, !narrow);
      byte(0xc1);
      mod(mode == 2 ? 7 : 4 + mode, d);
      byte(n);
      if (blockValues)
        values.end = d == sp ? SIZE_MAX : code.size();
    } else if (a)
      word((mode == 2 ? 0x93400000 : 0xd3400000) | ((mode ? n : 64 - n) << 16) |
           ((mode ? 63 : 63 - n) << 10) | (s << 5) | d);
    else
      word((mode ? 0x5013 : 0x1013) | (mode == 2 ? 0x40000000 : 0) | (n << 20) |
           (s << 15) | (d << 7));
  }
  void signExtend(int dst, int src, unsigned w) {
    physical(dst, src, 4 + std::countr_zero(w / 8));
  }
  void extend(int reg, unsigned w, bool sign = false) {
    if (w == 64)
      return;
    if (a)
      word((sign ? 0x93400000 : 0xd3400000) | ((w - 1) << 10) | (reg << 5) |
           reg);
    else if (x && (w == 32 || w == 16 || w == 8)) {
      if (sign)
        return signExtend(reg, reg, w);
      physical(reg, reg, 1 + std::countr_zero(w / 8));
    } else {
      shift(reg, reg, 64 - w, 0);
      shift(reg, reg, 64 - w, sign ? 2 : 1);
    }
  }
  void address(int d, Ref ref) {
    if (x) {
      rex(d, 0);
      byte(0x8d);
      byte(((d & 7) << 3) | 5);
      ref.addend = uint64_t(ref.addend) - 4;
      relocate(R_X86_64_PC32, ref);
      word(0);
    } else if (a) {
      relocate(R_AARCH64_ADR_PREL_PG_HI21, ref);
      word(0x90000000 | d);
      relocate(R_AARCH64_ADD_ABS_LO12_NC, ref);
      word(0x91000000 | (d << 5) | d);
    } else {
      string site = ".Lfiat" + to_string(code.size());
      define(site, true, true, 1);
      symbols.at(site).st_info = ELF64_ST_INFO(STB_LOCAL, STT_NOTYPE);
      relocate(R_RISCV_PCREL_HI20, ref);
      word(0x17 | (d << 7));
      relocate(R_RISCV_PCREL_LO12_I, {site});
      word(0x13 | (d << 15) | (d << 7));
    }
  }
  void direct(const string &name) {
    if (x) {
      byte(0xe8);
      relocate(R_X86_64_PLT32, {name, -4});
      word(0);
    } else if (a) {
      relocate(R_AARCH64_CALL26, {name});
      word(0x94000000);
    } else {
      relocate(R_RISCV_CALL_PLT, {name});
      word(0x97);
      word(0x80e7);
    }
  }
  void indirect() {
    if (x) {
      rex(0, tmp, false);
      byte(0xff);
      mod(2, tmp);
    } else
      word(a ? 0xd63f0000 | (tmp << 5) : 0xe7 | (tmp << 15));
  }
};
