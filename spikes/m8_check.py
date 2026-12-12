#!/usr/bin/env python3
"""M8 gate verification for fiatd and fiat-client (SPEC §10.4):
1. Socket permissions are 0600; HELLO/BUILD/OUT matches cold build byte-for-byte.
2. Early cutoff: editing a comment in lib/x64.fi triggers 0 rebuilds (cutoffs++).
3. Client isolation: two clients cannot observe each other's overlays.
4. Resilience: killing fiatd or ABI mismatch makes fiat-client fall back cleanly in-process.
5. SHUT terminates fiatd and removes the socket.
"""
import os, signal, socket, stat, struct, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIATD = os.path.join(ROOT, 'build', 'fiatd')
FIATC = os.path.join(ROOT, 'build', 'fiat-client')
FIAT0 = os.path.join(ROOT, 'build', 'fiat0')

OP_HELLO, OP_PUT, OP_DROP, OP_BUILD = 1, 2, 3, 4
OP_OUT, OP_DIAG, OP_NAMES, OP_RELOCS, OP_TRACE = 5, 6, 7, 8, 9
OP_CANCEL, OP_SHUT = 10, 11

def rpc(sock, rid, op, payload=b''):
    hdr = struct.pack('<IIB', 5 + len(payload), rid, op)
    sock.sendall(hdr + payload)
    rh = b''
    while len(rh) < 9:
        c = sock.recv(9 - len(rh))
        assert c, 'daemon closed socket'
        rh += c
    rest, _, st = struct.unpack('<IIB', rh)
    rem = rest - 5
    rp = b''
    while len(rp) < rem:
        c = sock.recv(rem - len(rp))
        assert c, 'daemon closed socket mid-payload'
        rp += c
    return st, rp

def wait_sock(path):
    for _ in range(100):
        if os.path.exists(path):
            return
        time.sleep(0.02)
    raise RuntimeError(f'fiatd socket did not appear: {path}')

def check_dependency(sock, tmp, filename, source, before, after):
    root = os.path.join(tmp, 'dep.fi')
    dep = os.path.join(tmp, filename)
    with open(root, 'w') as f:
        f.write(source)
    with open(dep, 'wb') as f:
        f.write(before)
    rid = 100
    for contents in (before, after):
        with open(dep, 'wb') as f:
            f.write(contents)
        subprocess.run([FIAT0, root, root + '.cold'], check=True, cwd=tmp)
        assert rpc(sock, rid, OP_BUILD, root.encode())[0] == 0
        with open(root + '.cold', 'rb') as f:
            assert rpc(sock, rid + 1, OP_OUT) == (0, f.read()), f'stale output after changing {filename}'
        rid += 2

def expect_busy(path):
    other = subprocess.Popen([FIATD, path], stderr=subprocess.PIPE)
    try:
        assert other.wait(timeout=2) != 0, 'daemon accepted an occupied socket path'
    finally:
        if other.poll() is None:
            other.terminate()
            other.wait(timeout=5)

with tempfile.TemporaryDirectory() as tmp:
    sock_path = os.path.join(tmp, 'fiat.sock')
    lux_src = os.path.join(ROOT, 'spikes', 'lux-x64.fi')
    ref_bin = os.path.join(tmp, 'lux.ref')
    subprocess.run([FIAT0, lux_src, ref_bin], check=True)
    ref_bytes = open(ref_bin, 'rb').read()

    # Occupied names must survive both startup and shutdown.
    occupied = os.path.join(tmp, 'occupied')
    with open(occupied, 'wb') as f:
        f.write(b'preserve')
    expect_busy(occupied)
    assert open(occupied, 'rb').read() == b'preserve'
    with subprocess.Popen([FIATD, sock_path]) as owner:
        try:
            wait_sock(sock_path)
            expect_busy(sock_path)
            os.unlink(sock_path)
            with open(sock_path, 'wb') as f:
                f.write(b'replacement')
        finally:
            owner.terminate()
    assert open(sock_path, 'rb').read() == b'replacement'
    os.unlink(sock_path)

    # Start fiatd
    d = subprocess.Popen([FIATD, sock_path], cwd=tmp)
    try:
        wait_sock(sock_path)
        mode = stat.S_IMODE(os.stat(sock_path).st_mode)
        assert mode == 0o600, f'expected socket mode 0600, got {oct(mode)}'

        # 1. Thin client build via daemon
        c_out = os.path.join(tmp, 'lux.cli')
        env = dict(os.environ, FIAT_SOCK=sock_path)
        subprocess.run([FIATC, lux_src, c_out], env=env, cwd=tmp, check=True)
        assert open(c_out, 'rb').read() == ref_bytes, 'fiat-client output != ref'

        # A relative root and a relative file() in an absolute root both
        # depend on the client's working directory, even with a shared socket.
        client_dir = os.path.join(tmp, 'client')
        os.mkdir(client_dir)
        for directory, value in ((tmp, 1), (client_dir, 2)):
            with open(os.path.join(directory, 'local.fi'), 'w') as f:
                f.write(f'emit 1, {value}\n')
            with open(os.path.join(directory, 'blob'), 'wb') as f:
                f.write(bytes([value]))
        absolute = os.path.join(tmp, 'read.fi')
        with open(absolute, 'w') as f:
            f.write('emit 1, file("blob")\n')
        for source in ('local.fi', absolute):
            for abi in ('1', '999'):
                subprocess.run([FIATC, '--abi', abi, source, c_out], cwd=client_dir, env=env, check=True)
                assert open(c_out, 'rb').read() == bytes([2]), 'built from daemon directory'

        # 2. Early cutoff: editing a comment in lib/x64.fi rebuilds 0 times
        s1 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s1.connect(sock_path)
        hello = struct.pack('<I', 1)
        assert rpc(s1, 1, OP_HELLO, hello + os.fsencode(client_dir))[0] == 1
        assert rpc(s1, 2, OP_HELLO, hello + os.fsencode(os.path.realpath(tmp)))[0] == 0
        # Populate overlays for a small program including lib/x64.fi
        x64_path = os.path.join(ROOT, 'lib', 'x64.fi')
        x64_txt = open(x64_path, 'rb').read()
        prog_path = os.path.join(tmp, 'u.fi')
        open(prog_path, 'w').write(f'include "{x64_path}"\norg 0x400000\nmov rax, 42\nret\n')
        assert rpc(s1, 2, OP_BUILD, prog_path.encode())[0] == 0
        _, out1 = rpc(s1, 3, OP_OUT)
        # Edit only a comment in lib/x64.fi via PUT
        commented = b'; edited comment for M8 early cutoff\n' + x64_txt
        assert rpc(s1, 4, OP_PUT, x64_path.encode() + b'\x00' + commented)[0] == 0
        assert rpc(s1, 5, OP_BUILD, prog_path.encode())[0] == 0
        _, out2 = rpc(s1, 6, OP_OUT)
        _, tr = rpc(s1, 7, OP_TRACE)
        assert out1 == out2, 'comment edit changed bytes'
        assert b'builds 1\ncutoffs 1\n' in tr, f'expected early cutoff (1 build, 1 cutoff), got:\n{tr.decode()}'
        print('ok  m8 fiatd socket 0600 + comment-edit early cutoff (builds=1, cutoffs=1)')

        check_dependency(s1, tmp, 'unit.fi', 'use\t"unit.fi" as U\nemit 1, U.value\n',
                         b'let value = 7\n', b'let value = 8\n')
        check_dependency(s1, tmp, 'tile.bin', 'emit 1, file("tile.bin")\n', b'A', b'B')
        print('ok  m8 file and unit dependency edits match cold output')

        # 3. Client isolation: s1 puts a modified prog_path; s2 must NOT see s1's overlay
        assert rpc(s1, 8, OP_PUT, prog_path.encode() + b'\x00' + f'include "{x64_path}"\norg 0x400000\nmov rax, 99\nret\n'.encode())[0] == 0
        assert rpc(s1, 9, OP_BUILD, prog_path.encode())[0] == 0
        _, out_s1 = rpc(s1, 10, OP_OUT)
        assert out_s1 != out1
        s1.close()

        s2 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s2.connect(sock_path)
        assert rpc(s2, 1, OP_HELLO, struct.pack('<I', 1))[0] == 0
        assert rpc(s2, 2, OP_BUILD, prog_path.encode())[0] == 0
        _, out_s2 = rpc(s2, 3, OP_OUT)
        assert out_s2 == out1, 'client s2 observed client s1 overlay!'
        print('ok  m8 client overlay isolation verified')

        # 4. ABI mismatch falls back transparently in-process
        c_abi = os.path.join(tmp, 'lux.abi')
        subprocess.run([FIATC, '--abi', '999', lux_src, c_abi], env=env, check=True)
        assert open(c_abi, 'rb').read() == ref_bytes, 'ABI mismatch fallback failed'

        # 5. SHUT cleanly exits fiatd and removes socket
        assert rpc(s2, 4, OP_SHUT)[0] == 0
        s2.close()
        d.wait(timeout=5)
        assert d.returncode == 0
        assert not os.path.exists(sock_path), 'fiatd did not unlink socket on SHUT'
        print('ok  m8 ABI mismatch fallback + clean SHUT verified')
    finally:
        if d.poll() is None:
            d.kill(); d.wait()

    # 6. Killing fiatd leaves fiat-client working cleanly via in-process fallback
    d2 = subprocess.Popen([FIATD, sock_path])
    wait_sock(sock_path)
    d2.send_signal(signal.SIGKILL)
    d2.wait()
    c_fb = os.path.join(tmp, 'lux.fallback')
    subprocess.run([FIATC, lux_src, c_fb], env=dict(os.environ, FIAT_SOCK=sock_path), check=True)
    assert open(c_fb, 'rb').read() == ref_bytes, 'post-SIGKILL fallback output != ref'
    print('ok  m8 post-SIGKILL in-process fallback verified')

    # A dead listener leaves a socket that a new daemon can reclaim.
    with subprocess.Popen([FIATD, sock_path]) as restarted:
        try:
            for _ in range(100):
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as check:
                    if check.connect_ex(sock_path) == 0:
                        break
                time.sleep(0.02)
            else:
                raise AssertionError('stale socket blocked daemon restart')
        finally:
            restarted.terminate()
