// Scalar BC to relocatable ELF. LLVM reads and verifies the module. Fiat
// selects integer recipes. The MC assembler resolves labels and relocations.
#include "fiat/dag.h"
#include <cstring>
#include <llvm/ADT/DenseSet.h>
#include <llvm/ADT/MapVector.h>
#include <llvm/ADT/SmallPtrSet.h>
#include <llvm/Bitcode/BitcodeReader.h>
#include <llvm/Config/llvm-config.h>
#include <llvm/IR/CFG.h>
#include <llvm/IR/Constants.h>
#include <llvm/IR/Instructions.h>
#include <llvm/IR/Module.h>
#include <llvm/IR/Operator.h>
#include <llvm/IR/Verifier.h>
#include <llvm/Support/FileSystem.h>
#include <llvm/Support/FileUtilities.h>
#include <llvm/Support/JSON.h>
#include <llvm/Support/MemoryBuffer.h>
#include <llvm/Support/Program.h>
#include <llvm/TargetParser/Triple.h>
#include <map>
#include <sstream>
#include <stdexcept>
#include <unordered_map>
#include <vector>
using namespace llvm;
using std::string, std::to_string;
using V = const Value *;
static void require(bool ok, const string &why) {
  if (!ok)
    throw std::runtime_error(why);
}
static unsigned width(Type *t) {
  if (t->isPointerTy() && !t->getPointerAddressSpace())
    return 64;
  if (t->isIntegerTy() && t->getIntegerBitWidth() <= 64)
    return t->getIntegerBitWidth();
  throw std::runtime_error("expected scalar integer or flat pointer");
}
static string symbol(const GlobalValue *g) {
  string n = g->getName().str();
  require(!n.empty() && !isdigit(static_cast<unsigned char>(n[0])) &&
              !n.starts_with(".Lfiat") &&
              n.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQR"
                                  "STUVWXYZ_0123456789.$") == string::npos,
          "unsupported symbol");
  return n;
}
struct Emitter {
  const DataLayout &dl;
  fp_target target;
  bool x, a, r;
  string sp, ret, tmp, addr;
  std::vector<string> args, saved;
  unsigned used, saveBase;
  std::unordered_map<V, int> slot, storage;
  std::unordered_map<V, string> label;
  std::map<string, string> covers, cache;
  std::ostringstream out;
  int seq = 0, frame, phiBase;
  size_t recipes = 0, ops = 0;
  Emitter(Module &m, const json::Object &table) : dl(m.getDataLayout()) {
    auto arch = Triple(m.getTargetTriple()).getArch();
    x = arch == Triple::x86_64;
    a = arch == Triple::aarch64;
    r = arch == Triple::riscv64;
    require((x || a || r) && dl.isLittleEndian() && dl.getPointerSize() == 8 &&
                Triple(m.getTargetTriple()).isOSLinux(),
            "requires 64-bit little-endian Linux");
    target = x ? FP_X64 : a ? FP_A64 : FP_RV64IM;
    sp = x ? "%rsp" : "sp";
    ret = x ? "%rax" : a ? "x0" : "a0";
    tmp = x ? "%r10" : a ? "x14" : "t4";
    addr = x ? "%r11" : a ? "x15" : "t5";
    if (x)
      args = {"%rdi", "%rsi", "%rdx", "%rcx", "%r8", "%r9"};
    else
      for (int i = 0; i < 8; ++i)
        args.push_back(string(a ? "x" : "a") + to_string(i));
    if (x)
      saved = {"%rbx", "%rbp", "%r12", "%r13", "%r14", "%r15"};
    else
      for (int k = 0; k < (a ? 10 : 12); k++)
        saved.push_back(a ? "x" + to_string(k + 19) : "s" + to_string(k));
    for (auto &kv : table) {
      auto key = kv.second.getAsString();
      require(key && fp_dag_arity(fp_dag_find(key->str().c_str())) == 2,
              "invalid binary cover");
      covers[kv.first.str()] = key->str();
    }
    if (r)
      line(".option norvc");
  }
  void line(const string &s) { out << s << '\n'; }
  string fresh() { return ".Lfiat" + to_string(seq++); }
  void mov(string d, string s) {
    if (d == s)
      return;
    line(x ? "movq " + s + ", " + d : (a ? "mov " : "mv ") + d + ", " + s);
  }
  void imm(string d, int64_t v) {
    if (!a) {
      line(x ? string(isInt<32>(v) ? "movq $" : "movabsq $") + to_string(v) +
                   ", " + d
             : "li " + d + ", " + to_string(v));
      return;
    }
    for (int i = 0; i < 64; i += 16) {
      unsigned part = (uint64_t(v) >> i) & 65535;
      if (!i || part)
        line(string(i ? "movk " : "movz ") + d + ", #" + to_string(part) +
             ", lsl #" + to_string(i));
    }
  }
  void plus(string d, string s) {
    line(x ? "addq " + s + ", " + d : "add " + d + ", " + d + ", " + s);
  }
  void offset(string d, string base, int n) {
    if (x)
      line("leaq " + to_string(n) + "(" + base + "), " + d);
    else if (r && n >= -2048 && n < 2048)
      line("addi " + d + ", " + base + ", " + to_string(n));
    else if (a && std::abs(n) < 4096)
      line(string(n < 0 ? "sub " : "add ") + d + ", " + base + ", #" +
           to_string(std::abs(n)));
    else {
      imm(addr, n);
      line("add " + d + ", " + base + ", " + addr);
    }
  }
  void stack(string reg, int n, bool store = false) {
    if (x) {
      string loc = to_string(n) + "(%rsp)";
      line("movq " + (store ? reg + ", " + loc : loc + ", " + reg));
      return;
    }
    string base = sp;
    if (n >= (a ? 32768 : 2048)) {
      offset(addr, sp, n);
      base = addr;
      n = 0;
    }
    string loc = a ? "[" + base + ", #" + to_string(n) + "]"
                   : to_string(n) + "(" + base + ")";
    line(string(a ? (store ? "str " : "ldr ") : (store ? "sd " : "ld ")) + reg +
         ", " + loc);
  }
  void extend(string reg, unsigned w, bool sign = false) {
    if (w == 64)
      return;
    string n = to_string(64 - w);
    if (x && reg == "%rax" && w == 32) {
      line(sign ? "movslq %eax, %rax" : "movl %eax, %eax");
      return;
    }
    if (x) {
      line("shlq $" + n + ", " + reg);
      line(string(sign ? "sarq $" : "shrq $") + n + ", " + reg);
    } else if (a)
      line(string(sign ? "sbfx " : "ubfx ") + reg + ", " + reg + ", #0, #" +
           to_string(w));
    else {
      line("slli " + reg + ", " + reg + ", " + n);
      line(string(sign ? "srai " : "srli ") + reg + ", " + reg + ", " + n);
    }
  }
  string ref(const Constant *c) {
    if (auto *g = dyn_cast<GlobalValue>(c))
      return symbol(g);
    if (auto *gep = dyn_cast<GEPOperator>(c)) {
      APInt off(64, 0);
      require(gep->accumulateConstantOffset(dl, off),
              "nonconstant initializer");
      return ref(cast<Constant>(gep->getPointerOperand())) + "+" +
             to_string(off.getSExtValue());
    }
    throw std::runtime_error("unsupported constant expression");
  }
  void get(V v, string reg, bool sign = false) {
    auto w = width(v->getType());
    if (auto *i = dyn_cast<ConstantInt>(v))
      imm(reg, sign ? i->getSExtValue() : i->getZExtValue());
    else if (isa<ConstantPointerNull, UndefValue>(v))
      imm(reg, 0);
    else if (auto *c = dyn_cast<Constant>(v)) {
      string s = ref(c);
      if (x)
        line("leaq " + s + "(%rip), " + reg);
      else if (a) {
        line("adrp " + reg + ", " + s);
        line("add " + reg + ", " + reg + ", :lo12:" + s);
      } else
        line("lla " + reg + ", " + s);
    } else {
      home(v, reg);
      if (sign)
        extend(reg, w, true);
    }
  }
  // On LLVM-defined inputs signed division is unsigned division of
  // magnitudes followed by sign restoration. Use wrapping operations also
  // for INT_MIN. The remainder has the dividend's sign.
  std::vector<fp_dag_node> graph(const string &key) {
    if (key != "sdiv" && key != "srem")
      return {{fp_dag_find(key.c_str()), 0, 1, 0}};
    std::vector<fp_dag_node> nodes = {{0, 0, 0, 63}};
    auto op = [&](const string &name, unsigned lhs, unsigned rhs) {
      nodes.push_back({fp_dag_find(covers.at(name).c_str()), lhs, rhs, 0});
      return unsigned(nodes.size() + 2);
    };
    auto applySign = [&](unsigned v, unsigned mask) {
      return op("sub", op("xor", v, mask), mask);
    };
    unsigned sx = op("ashr", 0, 3), sy = op("ashr", 1, 3);
    unsigned u = applySign(0, sx), v = applySign(1, sy);
    unsigned result = op(key == "sdiv" ? "udiv" : "urem", u, v);
    applySign(result, key == "sdiv" ? op("xor", sx, sy) : sx);
    return nodes;
  }
  // A complete DAG recipe takes ABI arguments and returns an ABI value.
  // Inline it at the use site, checking the exact final return instruction.
  void recipe(const string &key) {
    auto &bytes = cache[key];
    if (bytes.empty()) {
      auto nodes = graph(key);
      unsigned char data[FP_DAG_BYTES];
      size_t size =
          fp_dag_emit(nodes.data(), nodes.size(), target, data, sizeof data);
      string end = x   ? "\xc3"
                   : a ? string("\xc0\x03\x5f\xd6", 4)
                       : string("\x67\x80\0\0", 4);
      require(size > end.size() &&
                  !memcmp(data + size - end.size(), end.data(), end.size()),
              "no inline cover: " + key);
      bytes = ".byte ";
      for (size_t i = 0; i < size - end.size(); ++i)
        bytes += (i ? "," : "") + to_string(data[i]);
    }
    line(bytes);
    ++recipes;
  }
  void jump(string l) { line((x ? "jmp " : a ? "b " : "j ") + l); }
  void branch(string reg, string dest) {
    if (x) {
      line("testq " + reg + ", " + reg);
      line("jnz " + dest);
    } else if (a)
      line("cbnz " + reg + ", " + dest);
    else {
      string skip = fresh();
      line("beqz " + reg + ", " + skip);
      jump(dest);
      line(skip + ":");
    }
  }
  void edge(BasicBlock *from, BasicBlock *to) {
    // Avoid staging an entire edge unless a destination overlaps a
    // different source. The cyclic case always reads the old snapshot.
    SmallDenseSet<int, 8> writes;
    bool parallel = false;
    for (auto &p : to->phis()) {
      V source = p.getIncomingValueForBlock(from);
      if (slot.contains(source) && writes.contains(slot.at(source)))
        parallel = true;
      writes.insert(slot.at(&p));
    }
    if (!parallel) {
      for (auto &p : to->phis()) {
        V source = p.getIncomingValueForBlock(from);
        if (slot.contains(source) && slot.at(source) == slot.at(&p))
          continue;
        get(source, ret);
        home(&p, ret, true);
      }
      jump(label.at(to));
      return;
    }
    int n = phiBase;
    for (auto &p : to->phis()) {
      get(p.getIncomingValueForBlock(from), ret);
      stack(ret, n, true);
      n += 8;
    }
    n = phiBase;
    for (auto &p : to->phis()) {
      stack(ret, n);
      home(&p, ret, true);
      n += 8;
    }
    jump(label.at(to));
  }
  void cmp(string pred, V l, V b) {
    bool sign = pred[0] == 's';
    bool swap = pred.ends_with("gt") || pred.ends_with("le");
    bool inv = pred.ends_with("ge") || pred.ends_with("le") || pred == "eq";
    get(swap ? b : l, args[0], sign);
    get(swap ? l : b, args[1], sign);
    if (pred == "eq" || pred == "ne") {
      recipe(covers.at("xor"));
      mov(args[1], ret);
      imm(args[0], 0);
    }
    recipe(sign ? "rv64.slt.reg.reg.reg" : "rv64.sltu.reg.reg.reg");
    if (inv)
      line(x ? "xorq $1, %rax" : a ? "eor x0, x0, #1" : "xori a0, a0, 1");
  }
  void access(bool store, unsigned w) {
    unsigned i = w <= 8 ? 0 : w == 16 ? 1 : w == 32 ? 2 : w == 64 ? 3 : 4;
    require(i < 4, "unsupported memory width");
    if (x) {
      static const string src[] = {"%sil", "%si", "%esi", "%rsi"},
                          op[] = {"movb", "movw", "movl", "movq"},
                          load[] = {"movzbq (%rdi), %rax",
                                    "movzwq (%rdi), %rax", "movl (%rdi), %eax",
                                    "movq (%rdi), %rax"};
      line(store ? op[i] + " " + src[i] + ", (%rdi)" : load[i]);
    } else if (a) {
      static const string suf[] = {"b", "h", "", ""};
      line(string(store ? "str" : "ldr") + suf[i] + (i == 3 ? " x" : " w") +
           (store ? "1" : "0") + ", [x0]");
    } else {
      static const string st[] = {"sb", "sh", "sw", "sd"},
                          ld[] = {"lbu", "lhu", "lwu", "ld"};
      line(store ? st[i] + " a1, 0(a0)" : ld[i] + " a0, 0(a0)");
    }
  }
  void call(CallInst &c) {
    auto *f = c.getCalledFunction();
    string name = f ? symbol(f) : "";
    require(c.getCallingConv() == CallingConv::C ||
                (f && f->hasLocalLinkage() &&
                 c.getCallingConv() == CallingConv::Fast),
            "unsupported calling convention");
    if (f && f->isIntrinsic()) {
      auto is = [&](string stem) {
        return name.starts_with("llvm." + stem + ".");
      };
      if (is("lifetime") || name == "llvm.assume")
        return;
      if (is("memcpy") || is("memset") || is("memmove")) {
        require(cast<ConstantInt>(c.getArgOperand(3))->isZero(),
                "volatile intrinsic");
        name = is("memcpy") ? "memcpy" : is("memmove") ? "memmove" : "memset";
      } else {
        require(c.arg_size() > 0, "unsupported intrinsic " + name);
        V l = c.getArgOperand(0);
        auto w = width(l->getType());
        bool sign = is("smin") || is("smax");
        get(l, args[0], sign);
        if (is("cttz") && w == 64) {
          recipe("rv64.ctz.reg.reg");
          return;
        }
        if (is("bswap") && w == 32) {
          recipe("x64.bswap.reg32");
          return;
        }
        require(is("umin") || is("umax") || sign || is("usub.sat"),
                "unsupported intrinsic " + name);
        get(c.getArgOperand(1), args[1], sign);
        if (is("usub.sat")) {
          recipe("rv64.maxu.reg.reg.reg");
          mov(args[0], ret);
          get(c.getArgOperand(1), args[1]);
          recipe(covers.at("sub"));
        } else
          recipe(string("rv64.") + (is("smin") || is("umin") ? "min" : "max") +
                 (sign ? "" : "u") + ".reg.reg.reg");
        return;
      }
    }
    unsigned n = f && f->isIntrinsic() ? 3 : c.arg_size();
    require(!c.isInlineAsm() && !c.isMustTailCall() && !c.hasOperandBundles(),
            "unsupported call contract");
    if (x && c.getFunctionType()->isVarArg())
      line("xorl %eax, %eax");
    for (unsigned i = 0; i < n; ++i) {
      require(!c.paramHasAttr(i, Attribute::ByVal) &&
                  !c.paramHasAttr(i, Attribute::StructRet),
              "aggregate call");
      V v = c.getArgOperand(i);
      string reg = i < args.size() ? args[i] : tmp;
      get(v, reg,
          c.paramHasAttr(i, Attribute::SExt) ||
              (r && v->getType()->isIntegerTy(32)));
      if (i >= args.size())
        stack(reg, 8 * (i - args.size()), true);
    }
    if (f)
      line((a ? "bl " : "call ") + name);
    else {
      get(c.getCalledOperand(), tmp);
      line((x ? "call *" : a ? "blr " : "jalr ") + tmp);
    }
  }
  void instruction(Instruction &i) {
    ++ops;
    auto v = [&](int k) { return i.getOperand(k); };
    unsigned w = i.getType()->isVoidTy() ? 0 : width(i.getType());
    auto *bb = i.getParent();
    if (isa<PHINode>(i))
      return;
    if (isa<BinaryOperator>(i)) {
      string op = i.getOpcodeName();
      bool signedDiv = op == "sdiv" || op == "srem";
      get(v(0), args[0], signedDiv || op == "ashr");
      get(v(1), args[1], signedDiv);
      require(signedDiv || covers.contains(op), "unsupported binary " + op);
      recipe(signedDiv ? op : covers.at(op));
    } else if (auto *g = dyn_cast<GetElementPtrInst>(&i)) {
#if LLVM_VERSION_MAJOR >= 23
      SmallMapVector<Value *, APInt, 4> terms;
#else
      MapVector<Value *, APInt> terms;
#endif
      APInt off(64, 0);
      require(g->collectOffset(dl, 64, terms, off), "unsupported gep");
      get(g->getPointerOperand(), ret);
      if (off != 0) {
        imm(tmp, off.getSExtValue());
        plus(ret, tmp);
      }
      for (auto &[index, scale] : terms) {
        stack(ret, phiBase, true);
        get(index, args[0], true);
        if (scale != 1) {
          imm(args[1], scale.getSExtValue());
          recipe(covers.at("mul"));
        } else
          mov(ret, args[0]);
        stack(tmp, phiBase);
        plus(ret, tmp);
      }
    } else if (auto *ci = dyn_cast<ICmpInst>(&i)) {
      cmp(CmpInst::getPredicateName(ci->getPredicate()).str(), v(0), v(1));
    } else if (isa<SelectInst>(i)) {
      string yes = fresh(), end = fresh();
      get(v(0), ret);
      branch(ret, yes);
      get(v(2), ret);
      jump(end);
      line(yes + ":");
      get(v(1), ret);
      line(end + ":");
    } else if (isa<FreezeInst, TruncInst, SExtInst, ZExtInst, PtrToIntInst,
                   IntToPtrInst>(i) ||
               StringRef(i.getOpcodeName()) == "ptrtoaddr") {
      get(v(0), ret, isa<SExtInst>(i));
    } else if (auto *l = dyn_cast<LoadInst>(&i)) {
      require(l->isSimple(), "ordered load");
      get(v(0), args[0]);
      access(false, w);
    } else if (auto *s = dyn_cast<StoreInst>(&i)) {
      require(s->isSimple(), "ordered store");
      get(v(1), args[0]);
      get(v(0), args[1]);
      access(true, width(v(0)->getType()));
    } else if (isa<AllocaInst>(i))
      offset(ret, sp, storage.at(&i));
    else if (auto *c = dyn_cast<CallInst>(&i))
      call(*c);
#if LLVM_VERSION_MAJOR >= 23
    else if (auto *b = dyn_cast<UncondBrInst>(&i))
      edge(bb, b->getSuccessor(0));
    else if (auto *b = dyn_cast<CondBrInst>(&i)) {
#else
    else if (auto *b = dyn_cast<BranchInst>(&i)) {
      if (b->isUnconditional())
        return edge(bb, b->getSuccessor(0));
#endif
      string yes = fresh();
      get(b->getCondition(), ret);
      branch(ret, yes);
      edge(bb, b->getSuccessor(1));
      line(yes + ":");
      edge(bb, b->getSuccessor(0));
    } else if (auto *s = dyn_cast<SwitchInst>(&i)) {
      for (auto c : s->cases()) {
        string skip = fresh();
        cmp("ne", s->getCondition(), c.getCaseValue());
        branch(ret, skip);
        edge(bb, c.getCaseSuccessor());
        line(skip + ":");
      }
      edge(bb, s->getDefaultDest());
    } else if (auto *e = dyn_cast<ReturnInst>(&i)) {
      if (V value = e->getReturnValue())
        get(value, ret,
            i.getFunction()->hasRetAttribute(Attribute::SExt) ||
                (r && value->getType()->isIntegerTy(32)));
      if (!x)
        stack(a ? "x30" : "ra", frame - 8);
      preserve(false);
      offset(sp, sp, frame);
      line("ret");
    } else if (isa<UnreachableInst>(i))
      line(x ? "ud2" : a ? "brk #0" : "ebreak");
    else
      throw std::runtime_error(string("unsupported ") + i.getOpcodeName());
    if (w) {
      if (!isa<ICmpInst, SelectInst, ZExtInst, FreezeInst>(i) &&
          !(isa<LoadInst>(i) && w >= 8))
        extend(ret, w);
      home(&i, ret, true);
    }
  }
  void global(const GlobalValue &g, int align) {
    string s = symbol(&g);
    require(g.hasLocalLinkage() || g.hasExternalLinkage(),
            "unsupported linkage " + s);
    if (!g.hasLocalLinkage())
      line(".globl " + s);
    line(".balign " + to_string(align));
    line(".type " + s + (isa<Function>(g) ? ",%function" : ",%object"));
    line(s + ":");
  }
  void data(const Constant *c) {
    auto *t = c->getType();
    uint64_t size = dl.getTypeAllocSize(t);
    if (c->isNullValue() || isa<UndefValue>(c)) {
      line(".zero " + to_string(size));
      return;
    }
    if (auto *n = dyn_cast<ConstantInt>(c)) {
      require(t->getIntegerBitWidth() <= 64, "wide initializer");
      line(string(size == 1   ? ".byte "
                  : size == 2 ? ".short "
                  : size == 4 ? ".long "
                              : ".quad ") +
           to_string(n->getZExtValue()));
      return;
    }
    if (t->isPointerTy()) {
      line(".quad " + ref(c));
      return;
    }
    require(t->isArrayTy() || t->isStructTy(), "unsupported initializer");
    auto *st = dyn_cast<StructType>(t);
    auto count = st ? st->getNumElements() : t->getArrayNumElements();
    uint64_t pos = 0;
    for (unsigned k = 0; k < count; ++k) {
      auto *value = c->getAggregateElement(k);
      auto loc =
          st ? dl.getStructLayout(st)->getElementOffset(k).getFixedValue()
             : pos;
      if (loc > pos)
        line(".zero " + to_string(loc - pos));
      data(value);
      pos = loc + dl.getTypeAllocSize(value->getType());
    }
    if (size > pos)
      line(".zero " + to_string(size - pos));
  }
  // Walk backwards from each use to its definition. Phi operands are used
  // on incoming edges and all phi results start together at block entry.
  // Taking the hull of the live segments is conservative for loops and
  // out-of-order blocks. Equal endpoints interfere.
  void allocate(Function &f, int &bytes) {
    struct Interval {
      V val;
      int begin, end;
    };
    std::vector<Interval> ranges;
    std::unordered_map<V, int> pos;
    int next = 1;
    for (auto &arg : f.args())
      ranges.push_back({&arg, 0, 0});
    for (auto &bb : f) {
      pos[&bb] = next++;
      for (auto &i : bb) {
        int point = isa<PHINode>(i) ? pos[&bb] : next++;
        pos[&i] = point;
        if (!i.getType()->isVoidTy())
          ranges.push_back({&i, point, point});
      }
    }
    for (auto &iv : ranges) {
      auto *def = isa<Argument>(iv.val)
                      ? &f.getEntryBlock()
                      : cast<Instruction>(iv.val)->getParent();
      SmallPtrSet<const BasicBlock *, 16> seen;
      SmallVector<const BasicBlock *> work;
      auto visit = [&](const BasicBlock *bb, int end) {
        iv.end = std::max(iv.end, end);
        if (bb != def && seen.insert(bb).second) {
          iv.begin = std::min(iv.begin, pos.at(bb));
          work.push_back(bb);
        }
      };
      for (auto &u : iv.val->uses()) {
        auto *user = cast<Instruction>(u.getUser());
        if (auto *p = dyn_cast<PHINode>(user)) {
          auto *pred = p->getIncomingBlock(u);
          visit(pred, pos.at(pred->getTerminator()));
        } else
          visit(user->getParent(), pos.at(user));
      }
      while (!work.empty()) {
        auto *bb = work.pop_back_val();
        for (auto *pred : predecessors(bb))
          visit(pred, pos.at(pred->getTerminator()));
      }
    }
    std::stable_sort(ranges.begin(), ranges.end(),
                     [](auto &l, auto &r) { return l.begin < r.begin; });
    std::vector<int> until;
    for (auto &iv : ranges) {
      unsigned k = 0;
      while (k < until.size() && until[k] >= iv.begin)
        ++k;
      if (k == until.size())
        until.push_back(0);
      until[k] = iv.end;
      slot[iv.val] =
          k < saved.size() ? -1 - int(k) : bytes + 8 * int(k - saved.size());
    }
    used = std::min(saved.size(), until.size());
    bytes += 8 * (until.size() - used);
    saveBase = bytes;
    bytes += 8 * used;
  }
  void home(V v, string reg, bool write = false) {
    int n = slot.at(v);
    if (n >= 0)
      stack(reg, n, write);
    else if (write)
      mov(saved[-1 - n], reg);
    else
      mov(reg, saved[-1 - n]);
  }
  void preserve(bool write) {
    for (unsigned i = 0; i < used; i++)
      stack(saved[i], saveBase + 8 * i, write);
  }
  void function(Function &f) {
    require(!f.isVarArg() && (f.getCallingConv() == CallingConv::C ||
                              (f.hasLocalLinkage() &&
                               f.getCallingConv() == CallingConv::Fast)),
            "unsupported function ABI");
    slot.clear();
    storage.clear();
    label.clear();
    int bytes = 0, phis = 1;
    for (auto &bb : f) {
      label[&bb] = fresh();
      int n = 0;
      for (auto &i : bb) {
        if (auto *c = dyn_cast<CallInst>(&i))
          bytes = std::max(bytes, 8 * (int(c->arg_size()) - int(args.size())));
        n += isa<PHINode>(i);
      }
      phis = std::max(phis, n);
    }
    phiBase = bytes;
    bytes += 8 * phis;
    allocate(f, bytes);
    for (auto &bb : f)
      for (auto &i : bb)
        if (!i.getType()->isVoidTy()) {
          if (auto *al = dyn_cast<AllocaInst>(&i)) {
            auto n = al->getAllocationSize(dl);
            require(al->isStaticAlloca() && n && *n <= 1 << 24 &&
                        al->getAlign().value() <= 16,
                    "unsupported alloca");
            bytes = alignTo(bytes, 16);
            storage[al] = bytes;
            bytes += alignTo(n->getFixedValue(), 8);
          }
        }
    frame = alignTo(bytes + 8, 16) + (x ? 8 : 0);
    global(f, 16);
    offset(sp, sp, -frame);
    preserve(true);
    if (!x)
      stack(a ? "x30" : "ra", frame - 8, true);
    for (auto &arg : f.args()) {
      unsigned k = arg.getArgNo();
      require(!arg.hasByValAttr() && !arg.hasStructRetAttr(),
              "aggregate argument");
      if (k < args.size())
        mov(ret, args[k]);
      else
        stack(ret, frame + (x ? 8 : 0) + 8 * (k - args.size()));
      extend(ret, width(arg.getType()));
      home(&arg, ret, true);
    }
    for (auto &bb : f) {
      line(label.at(&bb) + ":");
      for (auto &i : bb)
        instruction(i);
    }
    string s = symbol(&f);
    line(".size " + s + ", .-" + s);
  }
  void emit(Module &m) {
    require(m.alias_empty() && m.ifunc_empty() &&
                m.getModuleInlineAsm().empty(),
            "unsupported module extensions");
    line(".data");
    for (auto &g : m.globals())
      if (g.hasInitializer()) {
        require(!g.isThreadLocal() && !g.hasSection(), "unsupported global");
        global(g, std::max(g.getAlign().valueOrOne().value(),
                           dl.getABITypeAlign(g.getValueType()).value()));
        data(g.getInitializer());
        string s = symbol(&g);
        line(".size " + s + ", .-" + s);
      }
    line(".text");
    for (auto &f : m)
      if (!f.isDeclaration())
        function(f);
    line(".section .note.GNU-stack,\"\",%progbits");
  }
};
int main(int argc, char **argv) try {
  require(argc == 4,
          "usage: llvm-object tools/llvm_covers.json input.bc output.o");
  LLVMContext ctx;
  auto db = MemoryBuffer::getFile(argv[1]);
  require(bool(db), "cannot read covers");
  auto parsed = json::parse((*db)->getBuffer());
  if (!parsed)
    throw std::runtime_error(toString(parsed.takeError()));
  auto file = MemoryBuffer::getFile(argv[2]);
  require(bool(file), "cannot read bitcode");
  auto module = parseBitcodeFile((*file)->getMemBufferRef(), ctx);
  if (!module)
    throw std::runtime_error(toString(module.takeError()));
  auto &m = **module;
  require(!verifyModule(m, &errs()), "invalid module");
  require(parsed->getAsObject() != nullptr, "expected a cover table");
  Emitter e(m, *parsed->getAsObject());
  e.emit(m);
  SmallString<128> path;
  int fd;
  require(!sys::fs::createTemporaryFile("fiat", "s", fd, path),
          "temporary file");
  FileRemover cleanup(path);
  {
    raw_fd_ostream stream(fd, true);
    stream << e.out.str();
    stream.flush();
    require(!stream.has_error(), "write failed");
  }
  auto mc = sys::findProgramByName("llvm-mc");
  require(bool(mc), "llvm-mc missing");
  string triple = "-triple=" + Triple(m.getTargetTriple()).str();
  SmallVector<StringRef> cmd = {*mc,  triple,  "-filetype=obj",
                                "-o", argv[3], path};
  if (e.r) {
    cmd.push_back("-mattr=+m,+a,+f,+d");
    cmd.push_back("-target-abi=lp64d");
  }
  require(sys::ExecuteAndWait(*mc, cmd) == 0, "assembly failed");
  errs() << argv[2] << ": " << e.ops << " IR instructions, " << e.recipes
         << " DAG recipes\n";
  return 0;
} catch (const std::exception &err) {
  errs() << "llvm-object: " << err.what() << "\n";
  return 1;
}
