"""S9: disassemble the Lira lexer with the rules that assembled it, then assemble the listing again."""
import sys, time, subprocess; sys.path.insert(0, 'tools'); import means as dis
bad = 0
for a in ('x64', 'a64'):
    outp, nmp = f'build/rev-{a}', f'build/rev-{a}.names'
    subprocess.run(['build/fiat', '--names', nmp, f'spikes/lexer-{a}.fi', outp], check=True)
    img = open(outp, 'rb').read()
    names = {l.split()[0]: int(l.split()[1]) for l in open(nmp)}
    lo, hi = names['start'], names['classes']; B = 0x400000
    code = img[lo-B:hi-B]; t = time.time(); D = dis.Dis(f'lib/{a}.fi'); t1 = time.time() - t
    rows = list(D.all(code, lo)); t2 = time.time() - t - t1; raw = sum(len(b) for _, b, _, s in rows if s is None)
    src = f'include "../lib/{a}.fi"\norg {lo}\n' + '\n'.join(x for _, _, x, _ in rows) + '\n'
    open(f'build/back-{a}.fi', 'w').write(src)
    subprocess.run(['build/fiat0', f'build/back-{a}.fi', f'build/back-{a}.bin'], check=True)
    back = open(f'build/back-{a}.bin', 'rb').read()
    odd = sum(s is False for *_, s in rows); ok = back == code; bad += not ok
    print('ok ' if ok else 'BAD', f'{a}: {len(code)} bytes, {sum(s is not None for *_, s in rows)} instructions, {raw} bytes not decoded, {odd} in an encoding Fiat would not pick, reassembles identically: {ok}   ({t1:.1f}s to start, {t2:.1f}s to learn the decoder and decode)')
    for ad, b, x, s in rows[40:46]: print(f'      {ad:x}  {b.hex():<16} {x}')
    for ad, b, x, s in [r for r in rows if r[3] is None][:6]: print('     undecoded', hex(ad), b.hex())
sys.exit(bad)
