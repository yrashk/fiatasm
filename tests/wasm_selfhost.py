"""Assemble src/fiat-x64.fi with Fiat's own Wasm compiler on the x64 runtime.

Requires build/fiat.wasm, build/fiat-x64, build/libfiatwasm.so and cc.
Run from the repository root. Guest writes stay in memory.
"""

from contextlib import ExitStack
import ctypes as c
from io import BytesIO
from pathlib import Path

from wasm_state import Module, image, own, state_api


ROOT = Path(__file__).resolve().parents[1]
SOURCE = 'src/fiat-x64.fi'
OUTPUT = 'out'
EXIT, HOST_ERROR = 100, 101
PAGE = 65536
BytePtr = c.POINTER(c.c_uint8)
Host = c.CFUNCTYPE(c.c_int, c.c_void_p, c.POINTER(c.c_uint64), BytePtr, c.c_size_t)


class Binding(c.Structure):
    _fields_ = [('module', c.c_char_p), ('field', c.c_char_p),
                ('params', BytePtr), ('results', BytePtr),
                ('nargs', c.c_size_t), ('nresults', c.c_size_t),
                ('call', Host), ('context', c.c_void_p)]


def host_api():
    lib = state_api()
    lib.fw_instance_link.argtypes = [c.c_void_p, c.POINTER(Binding), c.c_size_t,
                                     c.POINTER(c.c_void_p)]
    lib.fw_instance_link.restype = c.c_char_p
    lib.fw_instance_grow.argtypes = [c.c_void_p, c.c_uint32]
    lib.fw_instance_grow.restype = c.c_int
    return lib


def span(mem, ptr, size):
    if ptr + size > len(mem):
        raise ValueError(f'guest buffer out of range: {ptr}+{size}')
    return mem[ptr:ptr+size]


def path_at(mem, ptr):
    raw = bytes(mem[ptr:ptr+4096])
    name, end, _ = raw.partition(b'\0')
    if not end:
        raise ValueError('unterminated guest path')
    return name.decode()


def input_path(name):
    path = (ROOT / name).resolve()
    if not any(path.is_relative_to(ROOT / tree) for tree in ('src', 'lib')):
        raise PermissionError(name)
    return path


class Device:
    """One env.dev callback per instance, using the layout of tools/fiat-wasm.js."""

    def __init__(self):
        self.argv = []
        self.heap = 0x200000
        self.out = BytesIO()
        self.stderr = BytesIO()
        self.fds = {0: BytesIO(), 1: BytesIO(), 2: self.stderr}
        self.next_fd = 3
        self.exit_code = self.error = None
        params = (c.c_uint8 * 4)(0x7f, 0x7e, 0x7e, 0x7e)
        results = (c.c_uint8 * 1)(0x7e)
        self.binding = Binding(b'env', b'dev', params, results, 4, 1, Host(self.call), None)

    def call(self, context, slots, memory, size):
        try:
            device, a, b, n = slots[:4]
            if device == 4:  # DEV_EXIT unwinds through the native call chain.
                self.exit_code = a
                return EXIT
            mem = memoryview((c.c_uint8 * size).from_address(c.addressof(memory.contents))).cast('B')
            try:
                slots[0] = self.io(mem, device, a, b, n)
            except OSError:
                slots[0] = -1
            return 0
        except BaseException as exc:
            # ctypes callbacks cannot propagate Python exceptions across C.
            self.error = exc
            return HOST_ERROR

    def io(self, mem, device, a, b, n):
        if device == 0:  # READ
            if a not in self.fds or a in (1, 2) or self.fds[a] is self.out:
                return -1
            target = span(mem, b, n)
            data = self.fds[a].read(n)
            target[:len(data)] = data
            return len(data)
        if device == 1:  # WRITE
            if a not in (1, 2) and self.fds.get(a) is not self.out:
                return -1
            return self.fds[a].write(span(mem, b, n))
        if device == 2:  # OPEN
            name = path_at(mem, a)
            if b:
                if name != OUTPUT:
                    return -1
                self.out = stream = BytesIO()
            else:
                path = input_path(name)
                if path.suffix != '.fi' or not path.is_file():
                    return -1
                stream = BytesIO(path.read_bytes())
            fd = self.next_fd
            self.next_fd += 1
            self.fds[fd] = stream
            return fd
        if device == 3:  # CLOSE
            if a >= 3:
                self.fds.pop(a, None)
            return 0
        if device == 5:  # ARG
            if not self.argv:
                ptr = 0x2000
                for arg in ('fiat-wasm', SOURCE, OUTPUT):
                    data = arg.encode() + b'\0'
                    span(mem, ptr, len(data))[:] = data
                    self.argv.append(ptr)
                    ptr += len(data)
            return self.argv[a] if a < len(self.argv) else 0
        if device == 6:  # MEM
            start = self.heap
            end = start + ((a + 4095) & ~4095)
            if end > 1 << 32:
                return -1
            if end > len(mem):
                pages = (end - len(mem) + PAGE - 1) // PAGE
                if self.grow(pages) < 0:
                    return -1
            self.heap = end
            return start
        if device == 7:  # DIR
            path = input_path(path_at(mem, a))
            data = b''.join(name.encode() + b'\0' for name in sorted(p.name for p in path.iterdir()))
            if len(data) > n:
                return -1
            span(mem, b, len(data))[:] = data
            return len(data)
        raise ValueError(f'unexpected device slot {device}')


class Fiat(Module):
    def instance(self):
        device = Device()
        instance = own(self.stack, self.lib.fw_instance_free, self.lib.fw_instance_link,
                       self.handle, c.byref(device.binding), 1)
        device.grow = lambda pages: self.lib.fw_instance_grow(instance, pages)
        # Keep the callback and its signature alive as long as this instance.
        instance.device = device
        return instance


def verify(mode, instance, status, expected):
    device = instance.device
    if device.error is not None:
        raise RuntimeError(f'{mode} callback failed') from device.error
    if status != EXIT or device.exit_code != 0:
        detail = device.stderr.getvalue().decode(errors='replace')
        raise AssertionError(f'{mode} status {status}, exit {device.exit_code}: {detail}')
    actual = device.out.getvalue()
    if actual != expected:
        offset = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b),
                      min(len(actual), len(expected)))
        raise AssertionError(f'{mode}: first mismatch at byte {offset}, '
                             f'got {len(actual)} bytes, expected {len(expected)}')
    print(f'{mode}: {SOURCE} matches build/fiat-x64 ({len(actual)} bytes)', flush=True)


def main():
    lib = host_api()
    expected = (ROOT / 'build/fiat-x64').read_bytes()
    with ExitStack() as stack:
        module = Fiat(lib, stack, (ROOT / 'build/fiat.wasm').read_bytes())
        jit = own(stack, lib.fw_free, lib.fw_export, module.handle, b'_start', 6)
        instance = module.instance()
        module.link(['_start'])
        aot, symbol = module.linked['_start']
        if image(lib, jit) != image(lib, aot):
            raise AssertionError('JIT and AOT _start images differ')
        print('Running Fiat through JIT and linked AOT', flush=True)
        status = lib.fw_invoke(instance, jit, None, 0, None)
        verify('JIT', instance, status, expected)
        status = lib.fw_linked(module.aot, aot, getattr(module.guest, symbol), None, 0, None)
        verify('AOT', module.aot, status, expected)


if __name__ == '__main__':
    main()
