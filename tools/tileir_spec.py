"""Read the vendored CUDA Tile IR TableGen declarations used by the ISA pipeline."""

from pathlib import Path
import re
from typing import NamedTuple

IR_PATH = 'include/cuda_tile/Dialect/CudaTile/IR'
UPSTREAM = f'https://raw.githubusercontent.com/NVIDIA/cuda-tile/main/{IR_PATH}'
VENDOR = Path(__file__).resolve().parents[1] / 'third_party' / 'isa-specs' / 'tileir' / IR_PATH
VERSION = (13, 1)
TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|[<>()\[\]{},]')
DEFINITION = re.compile(r'^def\s+(\w+)\s*:', re.M)
DAG = re.compile(r'\blet\s+(arguments|results)\s*=\s*\((?:ins|outs)\b(.*?)\);[ \t]*(?://[^\n]*)?$', re.M | re.S)
SSA = re.compile(r'(?:CudaTile_\w*(?:Tile|TileType|TileOf|TileInt64Type|ViewType|TokenType)|'
                 r'Mma[FI]Op_(?:Operand|Result)TileType|(?:Ext|Trunc)IOp_IntegerType)\b')
# Rounding decorators in NVIDIA Dialect.td. AttrDefs.td supplies the actual
# discriminants and version gates for these variant names.
IEEE_ROUNDING = ('nearest_even', 'zero', 'negative_inf', 'positive_inf')
ROUNDING_VARIANTS = {
    'OnlyCudaTileIEEERoundingModes': IEEE_ROUNDING,
    'OnlyCudaTileFloatConversionRoundingModes': IEEE_ROUNDING + ('nearest_away',),
    'OnlyCudaTileDivFRoundingModes': IEEE_ROUNDING + ('approx', 'full'),
    'OnlyCudaTileSqrtRoundingModes': IEEE_ROUNDING + ('approx',),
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


def enums(text):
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
                            if (int(major), int(minor)) <= VERSION}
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


def fixed_encodings(opcode_text, ops_text, attr_text):
    """Select the public 13.1 fixed records whose fields have scalar encodings.

    Attributes precede the SSA operand group, preserving order within each group.
    Newer fields are omitted, as in NVIDIA's checked-in 13.1 negi fixture.
    """
    ops = operations(ops_text)
    enum_values = enums(attr_text)
    for opcode in opcodes(opcode_text):
        op = ops.get(opcode.name)
        if (opcode.family != 'Public' or op is None or op.version > VERSION or op.regions
                or not all(op.arguments + op.results)):
            continue
        results = tuple((f'rt{i}', 'index', ()) for i, f in enumerate(op.results)
                        if f.version <= VERSION and not f.constraint.startswith(('Optional<', 'Variadic<')))
        if len(results) != sum(f.version <= VERSION for f in op.results):
            continue
        attributes, operands = [], []
        for field in op.arguments:
            if field.version > VERSION:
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
                        raise ValueError(f'{opcode.name}: no 13.1 variants for {field.name}')
                attributes.append((field.name, 'enum', tuple(sorted(values))))
            elif constraint == 'UnitAttr':
                attributes.append((field.name, 'unit', (0, 1)))
            elif constraint == 'I64Attr':
                attributes.append((field.name, 'sleb', ()))
            elif constraint == 'StrAttr':
                attributes.append((field.name, 'index', ()))
            elif SSA.match(constraint):
                operands.append((field.name, 'index', ()))
            else:
                break  # Variadic/optional operands, composite attributes, and custom encodings.
        else:
            if op.pure or attributes:
                yield Encoding(opcode, results, tuple(attributes), tuple(operands))
