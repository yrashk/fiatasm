#!/usr/bin/env python3
"""Exercise Fiat's native REPL through pipes and a real pseudo-terminal."""

import errno
import fcntl
import os
from pathlib import Path
import pty
import platform
import re
import select
import signal
import subprocess
import struct
import sys
import termios
import tempfile
import time


FIAT = sys.argv[1]
IS_X64 = os.environ.get("FIAT_TEST_ARCH", platform.machine()) in ("x86_64", "amd64")
TITLE = b"x86-64" if IS_X64 else b"arm64"
PROMPT = b"\x1b[008G"
ANSI = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z]")


def batch(source):
    result = subprocess.run(
        [FIAT], input=source, text=True, capture_output=True, check=True, timeout=30
    )
    assert "\x1b" not in result.stdout, result.stdout
    return result.stdout, result.stderr


def test_native_state():
    flags = "cmp rdi, rdi\n:p $flags & 0x41" if IS_X64 else "cmp x0, x0\n:p $flags"
    simd = "movq xmm0, rsi\nmovq rdx, xmm0\n:p $rdx" if IS_X64 else "fmov d0, x1\nfmov x2, d0\n:p $x2"
    output, errors = batch(f"""
set r0, 40
add r0, 2
:p $r0
push r0
:x $sp, 8
set r0, 0
pop r0
:p $r0
{flags}
set r1, 0x3ff0000000000000
{simd}
:regs
:begin
double_add_one:
add r0, r0
add r0, 1
ret
:code
set r0, 20
call double_add_one
:p $r0
:begin
spin:
jmp spin
:run
:cancel
:p $r0
:reset
:p $r0
""")
    assert [line for line in output.splitlines() if re.fullmatch(r"0x[0-9a-f]{16}", line)] == [
        "0x000000000000002a", "0x000000000000002a", f"0x{0x40 if IS_X64 else 6:016x}",
        "0x3ff0000000000000", "0x0000000000000029", "0x0000000000000029",
        "0x0000000000000000",
    ], output
    assert "2a 00 00 00 00 00 00 00" in output
    assert ("rdx" if IS_X64 else "x2") + "  0x3ff0000000000000" in output
    assert "execution timed out; cell rolled back" in errors, errors


def test_memory_and_recovery():
    output, errors = batch("""
:x 10000
:x
:x @data
:run
:run unknown_instruction
org 16
:begin
struct Record
    field Record.tag :: t.u8
    field Record.value :: t.u64
struct.end
init record :: Record
    init.set Record.tag, 65
    init.set Record.value, 42
init.end
:data
:offset Record.value
:field record, Record.value
:symbols record
:x record, 16
:x @0, 2
:x @data, 2
:maps
lea r1, record
set r0, 66
st1 [r1 + 0], r0
:begin
set r0, 67
st1 [r1 + 0], r0
ld r0, [r3 + 0]
:run
:cancel
:p $r0
:x record, 1
:maps
""")
    assert "0x0000000000002710" in output and "Try :x" in output
    assert "rw-  stack  @stack" in output
    assert "rw-  data   @data" in output
    assert "r-x  code   @code" in output
    assert "No pending source." in output
    assert "Collecting a cell. :run executes" in output
    assert "offset  0x0000000000000008  size  0x0000000000000008" in output
    assert "2a 00 00 00 00 00 00 00" in output
    assert "|A.......*.......|" in output
    assert output.count("|A.|") == 2, output
    assert re.search(r"^record  0x[0-9a-f]{16}$", output, re.MULTILINE)
    assert "fault at 0x" in output and "(cell rolled back)" in output
    assert "\n0x0000000000000042\n" in output and "|B|" in output
    assert "That map alias is unavailable" in errors
    assert "no rule: unknown_instruction" in errors
    assert "org: the REPL assigns cell addresses" in errors


def test_archive_and_tutorial():
    nop = "1, 0x90" if IS_X64 else "4, 0xd503201f"
    output, errors = batch(f"""
ghost version[0] = 0
:code emit {nop} + last(version[0])
ghost version[0] = 1
:p version[0]
:tutorial ?
:tutorial memory
:tutorial structs
:tutorial registers
:tutorial missing
""")
    assert "submission would change committed bytes or addresses" in errors, errors
    assert output.startswith("0x0000000000000000\n"), output
    for clue in ("Fiat quick start", "|Fiat.|", ":field tutorial_point, TutorialPoint.value",
                 ":p $rdi" if IS_X64 else ":p $x0", "Unknown tutorial topic"):
        assert clue in output, (clue, output)


def test_rules():
    output, errors = batch("""
rule example.one d:reg => set d, 1
:begin
rule example.two d:reg
    set d, 2
end
:code
:rule example.*
:rule no?
:rule struct
:rule missing
""")
    assert not errors, errors
    assert "rule example.one d:reg => set d, 1" in output
    assert "rule example.two d:reg\n    set d, 2\nend" in output
    assert output.index("example.two") < output.index("example.one")
    assert ("<fiat>/gen/x64-ext.fi:" if IS_X64 else "<fiat>/gen/a64-ext.fi:") in output and "rule nop =>" in output
    assert "struct name\n    body...\n    struct.end" in output
    assert "No matching rules." in output


def test_targets():
    other = "arm64" if IS_X64 else "x86-64"
    statement = "mov x0, 42" if IS_X64 else "mov rax, 42"
    encoding = "40 05 80 d2" if IS_X64 else "48 c7 c0 2a 00 00 00"
    output, errors = batch(f"""
:target
:target {other}
:rule nop
{statement}
:x @code
:maps
:regs
:run
:target native
:reset
:target rv64
:rule add?
addi x10, x0, 42
:x @code, 4
:reset
:target native
set r0, 42
:p $r0
""")
    assert not errors, errors
    assert f"Target  {other}  (assemble only)" in output
    assert encoding in output and "r--  code   @code" in output
    assert "This target is assemble-only." in output
    assert "Use :reset to clear it before changing the target." in output
    assert "<fiat>/gen/rv64-ext.fi:" in output and "13 05 a0 02" in output
    assert output.rstrip().endswith("0x000000000000002a")

    branch_and_data = """repl_branch:
jmp repl_done
repl_payload:
emit 4, repl_payload - repl_branch
repl_done:
lea x10, repl_payload
"""
    with tempfile.TemporaryDirectory(prefix=".tmp", dir=".") as directory:
        source = Path(directory) / "native.fi"
        image = Path(directory) / "native.bin"
        source.write_text('include "../lib/lira-rv64.fi"\n' + branch_and_data)
        subprocess.run([str(Path(FIAT).parent / "fiat0"), source, image], check=True, timeout=8)
        cold = image.read_bytes()
    output, errors = batch(f":target rv64\n:begin\n{branch_and_data}:code\n:x repl_branch, {len(cold)}\n")
    assert not errors, errors
    rows = re.findall(r"^0x[0-9a-f]+  ([a-f0-9 ]+)\|", output, re.MULTILINE)
    assembled = b"".join(bytes.fromhex(row) for row in rows)
    assert assembled == cold + cold, (assembled, cold)


def test_guided_lessons():
    output, errors = batch(":tutorial next\n:tutorial next\n")
    assert not errors
    assert "Registers persist across cells." in output and "Collect a block" in output
    for topic, expected in (
        ("cells", "0x000000000000002a"),
        ("memory", "|Fiat.|"),
        ("structs", "offset  0x0000000000000008"),
        ("calls", "0x000000000000002a"),
        ("rules", "0x000000000000002a"),
        ("faults", "cell rolled back"),
        ("targets", "13 05 a0 02"),
    ):
        lesson, errors = batch(f":tutorial {topic}\n")
        assert not errors, errors
        source = "\n".join(line[2:] for line in lesson.splitlines() if line.startswith("  "))
        output, errors = batch(source + "\n")
        assert not errors, (topic, errors)
        assert expected in output, (topic, output)


def test_changed_include():
    with tempfile.TemporaryDirectory(prefix=".tmp", dir=".") as directory:
        source = Path(directory) / "data.fi"
        source.write_text("included_data:\nemit 1, 65\n")
        process = subprocess.Popen(
            [FIAT], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, bufsize=0,
        )
        try:
            process.stdin.write(f':begin\ninclude "{source}"\n:data\n:x included_data, 1\n'.encode())
            before = b""
            deadline = time.monotonic() + 8
            while b"|A|\n" not in before:
                assert select.select([process.stdout], [], [], max(0, deadline - time.monotonic()))[0], before
                chunk = os.read(process.stdout.fileno(), 4096)
                assert chunk, before
                before += chunk
            source.write_text("included_data:\nemit 1, 66\n")
            after, _ = process.communicate(b":x included_data, 1\n:quit\n", timeout=8)
            assert process.returncode == 0, (before, after)
            assert b"compiled source has changed" in after and b"|A|" not in after, after
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()


def test_terminal(panels=False):
    master, slave = pty.openpty()
    if panels:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 110, 0, 0))
    original = termios.tcgetattr(slave)
    env = {**os.environ, "TERM": "xterm-256color"}
    env.pop("NO_COLOR", None)
    process = subprocess.Popen([FIAT], stdin=slave, stdout=slave, stderr=slave, env=env)
    pending = b""

    def read_until(marker):
        nonlocal pending
        deadline = time.monotonic() + 8
        while marker not in pending:
            assert select.select([master], [], [], max(0, deadline - time.monotonic()))[0], (
                marker, pending
            )
            try:
                pending += os.read(master, 65536)
            except OSError as error:
                assert error.errno != errno.EIO, (marker, pending)
                raise
        end = pending.index(marker) + len(marker)
        result, pending = pending[:end], pending[end:]
        return ANSI.sub(b"", result)

    def send(keys):
        os.write(master, keys)

    try:
        header = read_until(PROMPT)
        assert b"FIAT  /  " + TITLE + b" native" in header
        assert b"QEMU guests\r\n" in header, header
        for isa in (b"arm64", b"x86-64", b"rv64"):
            assert b"    " + isa.ljust(7) + b"  " in header, header
        if panels:
            assert b"REGISTERS" in header and b"MEMORY" in header
            assert b"12 B/row" in header
            send(b"set r0, 40\r")
            assert (b"rdi" if IS_X64 else b"x0") + b"  0x0000000000000028" in read_until(PROMPT)
            send(b":x @stack, 8\r")
            assert b"MEMORY" in read_until(PROMPT)
            send(b":p 40+")
            send(b"\x1b[<0;55;4M\x1b[<32;62;4M\x1b[<0;62;4m")
            read_until(b"\x1b[002;064H")
            read_until(b"8 B/row")
            send(b"\x1b[<0;10;9M\x1b[<32;10;12M\x1b[<0;10;12m")
            read_until(b"\x1b[013;r")
            send(b"\x1b[<65;80;5M")
            assert b"REGISTERS" in read_until(b"MEMORY")
            send(b"2\r")
            assert b"0x000000000000002a" in read_until(PROMPT)
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
            if os.environ.get("FIAT_TEST_DOCKER"):
                process.send_signal(signal.SIGWINCH)
            read_until(b"\x1b[002;043H")
            read_until(PROMPT)
            send(b":panels off\r")
            assert b"REGISTERS" not in read_until(PROMPT)
            send(b":quit\r")
            assert process.wait(timeout=8) == 0
            return
        send(b":tut\t?\r")
        assert b"Fiat quick start" in read_until(PROMPT)
        send(b":x \t, 4\r")
        assert b"|....|" in read_until(PROMPT)
        send(b"add r\t")
        read_until(b"  r0  r1")
        assert b"r2" in read_until(b"\x1b[013G")
        send(b"0, 2\r")
        assert b"0x0000000000000002" in read_until(PROMPT)
        send(b"\x1b[A\x7f9\r")
        assert b"0x000000000000000b" in read_until(PROMPT)
        send(b"\x1b[200~set r0, 40\nadd r0, 2\x1b[201~:show\r")
        read_until(b"set r0, 40\r\nadd r0, 2\r\n")
        read_until(PROMPT)
        send(b":run\r")
        assert b"0x000000000000002a" in read_until(PROMPT)
        send(b":x @\t")
        maps = read_until(b"@code\r\n")
        assert b"@stack" in maps and b"@image" in maps and b"@data" not in maps
        send(b"\x03:rule no\t")
        if IS_X64:
            assert b"nop  not" in read_until(b"nop  not")
            send(b"p")
        send(b"\r")
        assert b"rule nop =>" in read_until(b"rule nop =>")
        read_until(PROMPT)
        send(b"\x1b[200~sample_text:\nemit 1, \"Fiat\", 0\x1b[201~:data\r")
        read_until(b"\x1b[?2004l")
        read_until(PROMPT)
        send(b":x sample_t, 5" + b"\x1b[D" * 3 + b"\t\r")
        assert b"|Fiat.|" in read_until(PROMPT)
        send(b":begin\rset r0, 10\r")
        read_until(b"\x1b[?2004l")
        read_until(b"\x1b[?2004l")
        read_until(PROMPT)
        send(b"\x1b[200~set r0, 99\n;" + b"x" * 1024 + b"\x1b[201~")
        read_until(b"Pasted block discarded")
        send(b":run\r")
        read_until(b"0x000000000000000a")
        send(b"\x03:quit\r")
        assert process.wait(timeout=8) == 0
        restored = termios.tcgetattr(slave)
        restored[3] &= ~getattr(termios, "PENDIN", 0)   # Darwin may mark queued input for retyping
        original[3] &= ~getattr(termios, "PENDIN", 0)
        assert restored == original, (restored, original)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        os.close(slave)
        os.close(master)


test_native_state()
test_memory_and_recovery()
test_archive_and_tutorial()
test_rules()
test_targets()
test_guided_lessons()
test_changed_include()
if not os.environ.get("FIAT_TEST_BATCH_ONLY"):
    test_terminal()
    test_terminal(panels=True)
print("REPL native state, maps, tutorial and terminal checks passed")
