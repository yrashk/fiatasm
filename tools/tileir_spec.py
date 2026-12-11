"""Read the vendored CUDA Tile IR TableGen declarations used by the ISA pipeline."""

from pathlib import Path
import re
from typing import NamedTuple

IR_PATH = 'include/cuda_tile/Dialect/CudaTile/IR'
UPSTREAM = f'https://raw.githubusercontent.com/NVIDIA/cuda-tile/main/{IR_PATH}'
VENDOR = Path(__file__).resolve().parents[1] / 'third_party' / 'isa-specs' / 'tileir' / IR_PATH
VERSION = (13, 1)
LATEST = (13, 5)
STRUCTURAL_OPS = ('entry', 'global', 'module')
PREVIEW_STRUCTURAL_OPS = ('extern_impl', 'func')
TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|[<>()\[\]{},]')
DEFINITION = re.compile(r'^def\s+(\w+)\s*:', re.M)
DAG = re.compile(r'\blet\s+(arguments|results)\s*=\s*\(\s*(?:ins|outs)\b(.*?)\);[ \t]*(?://[^\n]*)?$', re.M | re.S)
SSA = re.compile(r'(?:CudaTile_\w*(?:Tile|TileType|TileOf|TileInt64Type|ViewType|TokenType)|'
                 r'Mma(?:[FI]|FScaled)Op_(?:Operand|Result|Scale)TileType|(?:Ext|Trunc)IOp_IntegerType|PackOp_UnpackedType)\b')
# Rounding decorators in NVIDIA Dialect.td. AttrDefs.td supplies the actual
# discriminants and version gates for these variant names.
IEEE_ROUNDING = ('nearest_even', 'zero', 'negative_inf', 'positive_inf')
ROUNDING_VARIANTS = {
    'OnlyCudaTileIEEERoundingModes': IEEE_ROUNDING,
    'OnlyCudaTileFloatConversionRoundingModes': IEEE_ROUNDING + ('nearest_away',),
    'OnlyCudaTileDivFRoundingModes': IEEE_ROUNDING + ('approx', 'full'),
    'OnlyCudaTileSqrtRoundingModes': IEEE_ROUNDING + ('approx',),
    'OnlyCudaTileApproxFullRoundingModes': ('approx', 'full'),
    'OnlyCudaTileIntegerDivisionRoundingModes': ('zero', 'negative_inf', 'positive_inf'),
    'OnlyCudaTileIntegerRoundingModes': ('nearest_int_to_zero',),
    'OnlyCudaTileNearestEvenRoundingMode': ('nearest_even',),
}


class Opcode(NamedTuple):
    family: str
    name: str
    value: int

    @property
    def mnemonic(self):
        # Preserve the Schema v2 catalog's spelling, including acronym runs.
        return re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', self.name.removesuffix('Op')).lower()

    @property
    def head(self):
        prefix = 'tileir.preview.' if self.family == 'Preview' else 'tileir.'
        return prefix + self.mnemonic


class Field(NamedTuple):
    name: str
    constraint: str
    version: tuple
    traits: str


class Operation(NamedTuple):
    mnemonic: str
    version: tuple
    pure: bool
    regions: bool
    arguments: tuple
    results: tuple


def read(name):
    return (VENDOR / name).read_text(encoding='utf-8')


def opcodes(text):
    ranges = {'Public': (0, 0xfff), 'Preview': (0x4000, 0x4fff)}
    # Test-only declarations include both a separate range and reserved preview slots.
    text = re.sub(r'^#ifdef TILE_IR_INCLUDE_TESTS\b.*?^#endif[^\n]*', '', text, flags=re.M | re.S)
    entries = []
    seen = set()
    for family, name, number in re.findall(
        r'^def\s*:\s*(Public|Preview)Opcode<\s*CudaTile_(\w+Op)\s*,\s*(0x[\da-fA-F]+|\d+)\s*>',
        text, re.M,
    ):
        value = int(number, 0)
        low, high = ranges[family]
        if not low <= value <= high or value in seen:
            raise ValueError(f'invalid or duplicate Tile IR opcode: {name} = {number}')
        seen.add(value)
        entries.append(Opcode(family, name, value))
    if not entries:
        raise ValueError('no Tile IR opcodes found')
    return entries


def split_fields(text):
    """Split a TableGen list on its outer commas, ignoring quoted descriptions."""
    if not text.strip():
        return []
    closers = {'<': '>', '[': ']', '(': ')', '{': '}'}
    stack = []
    start = 0
    fields = []
    for token in TOKEN.finditer(text):
        char = token[0]
        if char in closers:
            stack.append(closers[char])
        elif char in closers.values():
            if not stack or stack.pop() != char:
                raise ValueError(f'unbalanced TableGen field list: {text}')
        elif char == ',' and not stack:
            fields.append(text[start:token.start()].strip())
            start = token.end()
    if stack:
        raise ValueError(f'unbalanced TableGen field list: {text}')
    return fields + [text[start:].strip()]


def parse_field(text):
    match = re.fullmatch(r'CudaTileArg<(.*)>\s*:\$(\w+)', text, re.S)
    if not match:
        return None  # A custom field form needs its own schema.
    args = split_fields(match[1])
    version = re.fullmatch(r'"(\d+)\.(\d+)"', args[2]) if len(args) >= 3 else None
    if version is None:
        return None
    return Field(match[2], args[0], tuple(map(int, version.groups())), ', '.join(args[3:]))


def operations(text):
    text = re.sub(r'^\s*//[^\n]*', '', text, flags=re.M)
    parts = DEFINITION.split(text)
    ops = {}
    for name, record in zip(parts[1::2], parts[2::2]):
        if not name.startswith('CudaTile_') or not name.endswith('Op'):
            continue
        # Class arguments begin with the textual mnemonic and introduction version.
        header = re.match(r'\s*\w+<\s*"([^"]+)"\s*,\s*"(\d+)\.(\d+)"([^{]*)', record)
        if header is None:
            continue
        mnemonic, major, minor, traits = header.groups()
        fields = {key: tuple(map(parse_field, split_fields(values))) for key, values in DAG.findall(record)}
        ops[name.removeprefix('CudaTile_')] = Operation(
            mnemonic, (int(major), int(minor)), bool(re.search(r'\bPure\b', traits)),
            bool(re.search(r'\blet\s+regions\s*=', record)),
            fields.get('arguments', ()), fields.get('results', ()),
        )
    return ops


def enums(text, version=VERSION):
    """Map enum declarations and their attribute wrappers to versioned values."""
    parts = DEFINITION.split(text)
    values = {}
    wrappers = {}
    case = re.compile(
        r'\bCudaTileI32EnumAttrCase<\s*"(?:\\.|[^"\\])*"\s*,\s*"[^"]+"\s*,\s*'
        r'(\d+)\s*,\s*"(\d+)\.(\d+)"\s*,\s*"([^"]+)"'
    )
    for name, record in zip(parts[1::2], parts[2::2]):
        if record.lstrip().startswith('CudaTileI32EnumAttr<'):
            values[name] = {int(value): spelling for value, major, minor, spelling in case.findall(record)
                            if (int(major), int(minor)) <= version}
        wrapper = re.match(r'\s*CudaTileEnumAttr<\s*(\w+)\s*,', record)
        if wrapper:
            wrappers[name] = wrapper[1]
    return values | {attr: values[enum] for attr, enum in wrappers.items() if enum in values}


class Encoding(NamedTuple):
    opcode: Opcode
    results: tuple
    attributes: tuple
    operands: tuple

    @property
    def fields(self):
        return self.results + self.attributes + self.operands


def fixed_encodings(opcode_text, ops_text, attr_text, version=VERSION):
    """Select public fixed records whose fields have scalar encodings.

    Attributes precede the SSA operand group, preserving order within each group.
    Newer fields are omitted, as in NVIDIA's checked-in 13.1 negi fixture.
    """
    ops = operations(ops_text)
    enum_values = enums(attr_text, version)
    for opcode in opcodes(opcode_text):
        op = ops.get(opcode.name)
        if (opcode.family != 'Public' or op is None or op.version > version or op.regions
                or not all(op.arguments + op.results)):
            continue
        results = tuple((f'rt{i}', 'index', ()) for i, f in enumerate(op.results)
                        if f.version <= version and not f.constraint.startswith(('Optional<', 'Variadic<')))
        if len(results) != sum(f.version <= version for f in op.results):
            continue
        attributes, operands = [], []
        for field in op.arguments:
            if field.version > version:
                continue
            constraint = field.constraint
            if constraint.startswith('DefaultValuedAttr<'):
                constraint = split_fields(constraint.removeprefix('DefaultValuedAttr<')[:-1])[0]
            if constraint in enum_values and enum_values[constraint]:
                values = enum_values[constraint]
                trait = re.search(r'\bOnlyCudaTile\w+RoundingModes?\b', field.traits)
                if trait:
                    variants = ROUNDING_VARIANTS[trait[0]]
                    values = {n: s for n, s in values.items() if s in variants}
                    if not values:
                        raise ValueError(f'{opcode.name}: no {version} variants for {field.name}')
                attributes.append((field.name, 'enum', tuple(sorted(values))))
            elif constraint == 'UnitAttr':
                attributes.append((field.name, 'unit', (0, 1)))
            elif constraint == 'I64Attr':
                attributes.append((field.name, 'index', ()))
            elif constraint == 'StrAttr':
                attributes.append((field.name, 'index', ()))
            elif SSA.match(constraint):
                operands.append((field.name, 'index', ()))
            else:
                break  # Variadic/optional operands, composite attributes, and custom encodings.
        else:
            if op.pure or attributes or opcode.name == 'MemoryFenceAliasTkoOp':
                yield Encoding(opcode, results, tuple(attributes), tuple(operands))


def fixed_profiles(opcode_text, ops_text, attr_text):
    """Group fixed rules by opcode and Fiat argument layout across 13.x."""
    profiles = {}
    for minor in range(VERSION[1], LATEST[1] + 1):
        for encoding in fixed_encodings(opcode_text, ops_text, attr_text, (13, minor)):
            fields = tuple((name, kind) for name, kind, _ in encoding.fields)
            profiles.setdefault((encoding.opcode, fields), []).append((minor, encoding))
    for forms in profiles.values():
        minors = [minor for minor, _ in forms]
        if minors != list(range(minors[0], minors[-1] + 1)):
            raise ValueError(f'non-contiguous Tile IR profile: {forms[0][1].opcode.name}')
        yield forms


# Layouts also observable in NVIDIA's checked-in 13.1 versioning fixtures.
# The fields in single variadic groups share one operand count, while
# MakeTensorView's two variable segments each have their own count.
RECORD_FORMS = {
    'ConstantOp': ('rt0, constant_index', (
        'tileir.field.index rt0', 'tileir.field.index constant_index',
    )),
    'ContinueOp': ('values', ('tileir.uleb 0', 'tileir.field.list values')),
    'ExtractOp': ('rt0, source, indices', (
        'tileir.uleb 1', 'tileir.field.index rt0',
        'tileir.field.length indices, .count', 'tileir.uleb .count + 1',
        'tileir.field.index source', 'tileir.field.indices indices',
    )),
    'LoopOp': ('results, initial_values', (
        'tileir.field.length results, .results', 'tileir.field.length initial_values, .initial',
        'assert .results == .initial, "Tile IR loop needs one initial value per result"',
        'tileir.uleb .results', 'tileir.field.indices results',
        'tileir.uleb .initial', 'tileir.field.indices initial_values', 'tileir.uleb 1',
    )),
    'MakeTensorViewOp': ('rt0, base, shape, strides', (
        'tileir.uleb 1', 'tileir.field.index rt0', 'tileir.field.index base',
        'tileir.field.list shape', 'tileir.field.list strides',
    )),
    'PrintTkoOp': ('message, values', (
        'tileir.field.version 1, 1', 'tileir.uleb 0',
        'tileir.field.index message', 'tileir.field.list values',
    )),
    'ReturnOp': ('values', ('tileir.uleb 0', 'tileir.field.list values')),
}


RECORD_FORMS.update({
    'AllocaOp': ('rt0, num_elem, alignment, shared', (
        'assert (shared == 0) | (shared == 1), "invalid Tile IR alloca global flag"',
        'assert (alignment > 0) & ((alignment & (alignment - 1)) == 0), "invalid Tile IR allocation alignment"',
        'tileir.field.indices [(rt0) (shared) (num_elem) (alignment)]',
    )),
    'AtomicCASTkoOp': ('rt0, rt1, ordering, scope, pointers, cmp, value, mask, token', (
        'tileir.field.indices [(rt0) (rt1)]', 'tileir.uleb (mask >= 0) | ((token >= 0) << 1)',
        'tileir.field.ordering ordering, scope, 1, 4',
        'tileir.field.indices [(pointers) (cmp) (value)]',
        'tileir.field.optional mask', 'tileir.field.optional token',
    )),
    'AtomicRMWTkoOp': ('rt0, rt1, ordering, scope, mode, pointers, value, mask, token', (
        'assert (mode >= 0) & (mode <= 9), "invalid Tile IR atomic RMW mode"',
        'tileir.field.indices [(rt0) (rt1)]', 'tileir.uleb (mask >= 0) | ((token >= 0) << 1)',
        'tileir.field.ordering ordering, scope, 1, 4',
        'tileir.field.indices [(mode) (pointers) (value)]',
        'tileir.field.optional mask', 'tileir.field.optional token',
    )),
    'AtomicRedViewTkoOp': ('rt0, ordering, scope, mode, inbounds, view, indices, value, token', (
        'assert (mode >= 0) & (mode <= 8), "invalid Tile IR atomic reduction mode"',
        'tileir.field.indices [(1) (rt0) (token >= 0)]', 'tileir.field.ordering ordering, scope, 1, 1',
        'assert scope <= 1, "invalid Tile IR atomic view scope"', 'tileir.uleb mode',
        'tileir.field.inbounds 5, inbounds, indices', 'tileir.field.index view',
        'tileir.field.list indices', 'tileir.field.index value', 'tileir.field.optional token',
    )),
    'BreakOp': ('values', ('tileir.uleb 0', 'tileir.field.list values')),
    'ForOp': ('results, lower, upper, step, initial_values, unsigned_cmp', (
        'tileir.field.length results, .results', 'tileir.field.length initial_values, .initial',
        'assert .results == .initial, "Tile IR for needs one initial value per result"',
        'tileir.uleb .results', 'tileir.field.indices results', 'tileir.field.for_flag unsigned_cmp',
        'tileir.field.indices [(.initial + 3) (lower) (upper) (step)]',
        'tileir.field.indices initial_values', 'tileir.uleb 1',
    )),
    'GetGlobalOp': ('rt0, name', ('tileir.field.indices [(rt0) (name)]',)),
    'GetIndexSpaceShapeOp': ('results, view', ('tileir.field.list results', 'tileir.field.index view')),
    'GetTensorShapeOp': ('results, view', ('tileir.field.list results', 'tileir.field.index view')),
    'IfOp': ('results, condition', ('tileir.field.list results', 'tileir.field.index condition', 'tileir.uleb 2')),
    'InsertOp': ('rt0, source, destination, indices', (
        'tileir.field.length indices, .count',
        'tileir.field.indices [(1) (rt0) (.count + 2) (source) (destination)]',
        'tileir.field.indices indices',
    )),
    'JoinTokensOp': ('rt0, tokens', ('tileir.field.indices [(1) (rt0)]', 'tileir.field.list tokens')),
    'LoadPtrTkoOp': ('rt0, rt1, ordering, scope, hints, source, mask, padding, token', (
        'tileir.field.indices [(rt0) (rt1)]', 'tileir.field.memory_flags scope, hints, mask, padding, token',
        'tileir.field.ordering ordering, scope, 0, 2', 'tileir.field.raw hints, 1', 'tileir.field.index source',
        'tileir.field.optional mask', 'tileir.field.optional padding', 'tileir.field.optional token',
    )),
    'LoadViewTkoOp': ('rt0, rt1, ordering, scope, hints, inbounds, view, indices, token', (
        'tileir.field.indices [(2) (rt0) (rt1)]', 'tileir.field.memory_flags scope, hints, token, -1, -1',
        'tileir.field.ordering ordering, scope, 0, 2', 'tileir.field.raw hints, 1',
        'tileir.field.inbounds 4, inbounds, indices',
        'tileir.field.index view', 'tileir.field.list indices', 'tileir.field.optional token',
    )),
    'MultimemLoadReduceViewTkoOp': ('rt0, rt1, ordering, scope, reduction, inbounds, view, indices, token', (
        'assert (reduction >= 0) & (reduction <= 7), "invalid Tile IR multimem reduction"',
        'tileir.field.indices [(2) (rt0) (rt1)]', 'tileir.uleb (scope >= 0) | ((token >= 0) << 1)',
        'tileir.field.ordering ordering, scope, 0, 2', 'tileir.uleb reduction',
        'tileir.field.inbounds 5, inbounds, indices', 'tileir.field.index view',
        'tileir.field.list indices', 'tileir.field.optional token',
    )),
    'MultimemReduceViewTkoOp': ('rt0, ordering, scope, reduction, inbounds, view, value, indices, token', (
        'assert (reduction >= 0) & (reduction <= 7), "invalid Tile IR multimem reduction"',
        'assert ordering != 2, "invalid Tile IR store ordering"',
        'tileir.field.indices [(1) (rt0) (token >= 0)]',
        'tileir.field.ordering ordering, scope, 1, 3', 'tileir.uleb reduction',
        'tileir.field.inbounds 5, inbounds, indices', 'tileir.field.indices [(view) (value)]',
        'tileir.field.list indices', 'tileir.field.optional token',
    )),
    'MultimemStoreViewTkoOp': ('rt0, ordering, scope, inbounds, view, value, indices, token', (
        'assert ordering != 2, "invalid Tile IR store ordering"',
        'tileir.field.indices [(1) (rt0)]', 'tileir.uleb (scope >= 0) | ((token >= 0) << 1)',
        'tileir.field.ordering ordering, scope, 0, 3', 'tileir.field.inbounds 5, inbounds, indices',
        'tileir.field.indices [(view) (value)]', 'tileir.field.list indices', 'tileir.field.optional token',
    )),
    'PermuteOp': ('rt0, source, permutation', (
        'tileir.field.index rt0', 'tileir.field.learray permutation, 4', 'tileir.field.index source',
    )),
    'ReduceOp': ('results, dim, identities, operands', (
        'tileir.field.aggregate results, operands, .count', 'tileir.field.index dim',
        'tileir.uleb .count', 'tileir.field.raw identities, 1',
        'tileir.field.list operands', 'tileir.uleb 1',
    )),
    'ScanOp': ('results, dim, reverse, identities, operands', (
        'assert (reverse == 0) | (reverse == 1), "invalid Tile IR scan direction"',
        'tileir.field.aggregate results, operands, .count', 'tileir.field.index dim',
        'emit 1, reverse', 'tileir.uleb .count', 'tileir.field.raw identities, 1',
        'tileir.field.list operands', 'tileir.uleb 1',
    )),
    'StorePtrTkoOp': ('rt0, ordering, scope, hints, destination, value, mask, token', (
        'assert ordering != 2, "invalid Tile IR store ordering"', 'tileir.field.index rt0',
        'tileir.field.memory_flags scope, hints, mask, token, -1',
        'tileir.field.ordering ordering, scope, 0, 3', 'tileir.field.raw hints, 1',
        'tileir.field.indices [(destination) (value)]',
        'tileir.field.optional mask', 'tileir.field.optional token',
    )),
    'StoreViewTkoOp': ('rt0, ordering, scope, hints, inbounds, value, view, indices, token', (
        'assert ordering != 2, "invalid Tile IR store ordering"', 'tileir.field.indices [(1) (rt0)]',
        'tileir.field.memory_flags scope, hints, token, -1, -1',
        'tileir.field.ordering ordering, scope, 0, 3', 'tileir.field.raw hints, 1',
        'tileir.field.inbounds 4, inbounds, indices', 'tileir.field.indices [(value) (view)]',
        'tileir.field.list indices', 'tileir.field.optional token',
    )),
    'YieldOp': ('values', ('tileir.uleb 0', 'tileir.field.list values')),
})

for _gdc in ('GdcLaunchDependentsTkoOp', 'GdcWaitTkoOp'):
    RECORD_FORMS[_gdc] = ('rt0, token', (
        'tileir.field.indices [(rt0) (token >= 0)]', 'tileir.field.optional token',
    ))


EXTRA_FORMS = {
    'AssumeOp': (
        ('rt0, value, "div_by", divisor', (
            'assert (divisor > 0) & ((divisor & (divisor - 1)) == 0), "invalid Tile IR divisor"',
            'tileir.field.indices [(rt0) (tileir.attr.div_by) (divisor) (0) (value)]',
        )),
        ('rt0, value, "same_elements", shape', (
            'tileir.field.indices [(rt0) (tileir.attr.same_elements)]',
            'tileir.field.learray shape, 8', 'tileir.field.index value',
        )),
        ('rt0, value, "bounded", mask, lower, upper', (
            'assert (mask >= 0) & (mask <= 3), "invalid Tile IR bound mask"',
            'tileir.field.indices [(rt0) (tileir.attr.bounded) (mask)]',
            'if mask & 1', '    tileir.sleb lower', 'end',
            'if mask & 2', '    tileir.sleb upper', 'end',
            'tileir.field.index value',
        )),
    ),
    'PrintTkoOp': (
        ('rt0, message, values, token', (
            'tileir.field.version 2, 5', 'tileir.field.indices [(1) (rt0) (token >= 0) (message)]',
            'tileir.field.list values', 'tileir.field.optional token',
        )),
    ),
    'CallOp': (
        ('results, callee, operands, const_count, const_args, arg_attrs, res_attrs', (
            'tileir.field.list results',
            'tileir.field.length arg_attrs, .arg_size', 'tileir.field.length res_attrs, .res_size',
            'tileir.uleb (.arg_size != 0) | ((.res_size != 0) << 1)',
            'tileir.field.indices [(callee) (const_count)]', 'tileir.field.raw const_args, 1',
            'tileir.field.raw arg_attrs, 1', 'tileir.field.raw res_attrs, 1',
            'tileir.field.list operands',
        )),
    ),
}

def record_encodings(opcode_text, preview_ops, preview_features):
    # The preview byte layouts below apply only to the pinned SIMT declarations.
    if not re.search(r'CudaTilePreviewFeature<"SIMT",\s*1,\s*"simt">', preview_features):
        raise ValueError('missing Tile IR SIMT preview feature')
    for opcode in opcodes(opcode_text):
        if opcode.family == 'Preview':
            if not re.search(rf'def\s+CudaTile_{opcode.name}\s*:\s*CudaTilePreviewOpDef'
                             r'<\s*"\w+",\s*CudaTile_SIMTPreviewFeature\b', preview_ops):
                raise ValueError(f'unrecognized preview feature for {opcode.name}')
        if opcode.name in RECORD_FORMS:
            pattern, fields = RECORD_FORMS[opcode.name]
            yield opcode, pattern, fields
        for pattern, fields in EXTRA_FORMS.get(opcode.name, ()):
            yield opcode, pattern, fields
