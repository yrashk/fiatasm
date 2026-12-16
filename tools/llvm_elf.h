// Little-endian Linux ET_REL writer for the scalar bitcode backend.
#pragma once
#include <bit>
#include <elf.h>
#include <fstream>

struct Object {
  static_assert(std::endian::native == std::endian::little);
  enum { Text = 1, Data, TextRel, DataRel, Symbols, Strings, Stack, Count };
  struct Ref {
    string name;
    int64_t addend = 0;
  };
  struct Rel {
    unsigned section, type;
    size_t offset;
    Ref ref;
  };
  std::map<string, Elf64_Sym> symbols;
  std::vector<Rel> rels;
  string code, init;
  size_t alignment = 1, textAlignment = 16;
  bool x, a, r;
  void byte(unsigned n) { code.push_back(char(n)); }
  void word(uint32_t n) { code.append(reinterpret_cast<const char *>(&n), 4); }
  void define(const string &s, bool local, bool fn, size_t align) {
    auto &buf = fn ? code : init;
    if (!fn)
      alignment = std::max(alignment, align);
    buf.resize(alignTo(buf.size(), align));
    auto &v = symbols[s];
    require(!v.st_shndx, "duplicate symbol");
    v.st_info = ELF64_ST_INFO(local ? STB_LOCAL : STB_GLOBAL,
                              fn ? STT_FUNC : STT_OBJECT);
    v.st_shndx = fn ? Text : Data;
    v.st_value = buf.size();
  }
  void finish(const string &s) {
    auto &v = symbols.at(s);
    v.st_size = (v.st_shndx == Text ? code : init).size() - v.st_value;
  }
  void relocate(unsigned type, Ref ref, bool data = false) {
    if (!symbols.contains(ref.name))
      symbols[ref.name].st_info = ELF64_ST_INFO(STB_GLOBAL, STT_NOTYPE);
    rels.push_back(
        {data ? Data : Text, type, data ? init.size() : code.size(), ref});
  }
  void write(const char *file) {
    Elf64_Ehdr h{};
    memcpy(h.e_ident, ELFMAG, SELFMAG);
    h.e_ident[EI_CLASS] = ELFCLASS64;
    h.e_ident[EI_DATA] = ELFDATA2LSB;
    h.e_ident[EI_VERSION] = h.e_version = EV_CURRENT;
    h.e_type = ET_REL;
    h.e_machine = x ? EM_X86_64 : a ? EM_AARCH64 : EM_RISCV;
    h.e_flags = r ? EF_RISCV_FLOAT_ABI_DOUBLE : 0;
    h.e_ehsize = sizeof h;
    h.e_shentsize = sizeof(Elf64_Shdr);
    h.e_shnum = Count;
    h.e_shstrndx = Strings;
    Elf64_Shdr sh[Count]{};
    string names(1, 0), bytes(sizeof h, 0);
    auto intern = [&](const string &s) {
      auto off = names.size();
      names += s;
      names += char(0);
      return off;
    };
    auto section = [&](unsigned id, const char *name, unsigned type,
                       unsigned flags, size_t align, const void *p, size_t size,
                       size_t stride = 0) {
      auto &v = sh[id];
      v.sh_name = intern(name);
      v.sh_type = type;
      v.sh_flags = flags;
      v.sh_addralign = align;
      bytes.resize(alignTo(bytes.size(), align));
      v.sh_offset = bytes.size();
      v.sh_size = size;
      v.sh_entsize = stride;
      if (size)
        bytes.append(static_cast<const char *>(p), size);
    };
    section(Text, ".text", SHT_PROGBITS, SHF_ALLOC | SHF_EXECINSTR, textAlignment,
            code.data(), code.size());
    section(Data, ".data", SHT_PROGBITS, SHF_ALLOC | SHF_WRITE, alignment,
            init.data(), init.size());
    section(Stack, ".note.GNU-stack", SHT_PROGBITS, 0, 1, nullptr, 0);
    std::vector<Elf64_Sym> syms(1);
    std::map<string, unsigned> ids;
    for (int bind : {STB_LOCAL, STB_GLOBAL}) {
      if (bind == STB_GLOBAL)
        sh[Symbols].sh_info = syms.size();
      for (auto &[name, v] : symbols)
        if (ELF64_ST_BIND(v.st_info) == bind) {
          ids[name] = syms.size();
          v.st_name = intern(name);
          syms.push_back(v);
        }
    }
    sh[Symbols].sh_link = Strings;
    section(Symbols, ".symtab", SHT_SYMTAB, 0, 8, syms.data(),
            syms.size() * sizeof(Elf64_Sym), sizeof(Elf64_Sym));
    for (unsigned target : {Text, Data}) {
      std::vector<Elf64_Rela> entries;
      for (auto &rel : rels)
        if (rel.section == target)
          entries.push_back({rel.offset,
                             ELF64_R_INFO(ids.at(rel.ref.name), rel.type),
                             rel.ref.addend});
      auto id = target == Text ? TextRel : DataRel;
      sh[id].sh_link = Symbols;
      sh[id].sh_info = target;
      section(id, target == Text ? ".rela.text" : ".rela.data", SHT_RELA, 0, 8,
              entries.data(), entries.size() * sizeof(Elf64_Rela),
              sizeof(Elf64_Rela));
    }
    sh[Strings].sh_name = intern(".strtab");
    sh[Strings].sh_type = SHT_STRTAB;
    sh[Strings].sh_addralign = 1;
    sh[Strings].sh_offset = bytes.size();
    sh[Strings].sh_size = names.size();
    bytes += names;
    h.e_shoff = alignTo(bytes.size(), 8);
    bytes.resize(h.e_shoff);
    bytes.append(reinterpret_cast<const char *>(sh), sizeof sh);
    memcpy(bytes.data(), &h, sizeof h);
    std::ofstream stream(file, std::ios::binary);
    stream.write(bytes.data(), bytes.size());
    stream.close();
    require(bool(stream), "object write failed");
  }
};
