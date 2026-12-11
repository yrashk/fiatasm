#!/usr/bin/env python3
"""Fiat Language Server (LSP 3.17 over stdio, backed by build/fiat --session).

Supports:
  - initialize / initialized / shutdown / exit
  - textDocument/didOpen, textDocument/didChange -> live textDocument/publishDiagnostics
  - textDocument/hover -> @says/@from annotations, rule definitions, or line info
  - textDocument/definition -> jump to label/let/rule definition
  - textDocument/documentSymbol -> labels, rules, and lets
"""
import hashlib, json, os, re, subprocess, sys
from urllib.parse import urlparse, unquote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_FIAT = os.path.join(ROOT, 'build', 'fiat')

SOURCE_SPACE = b' \t\r'
LITERAL = rb"""(?:"[^"]*"|'[^']')"""
QUOTES_AND_COMMENTS = re.compile(LITERAL + rb"""|["';]""")
FILE_WORD = re.compile(rb'(?<![A-Za-z_.])file(?![A-Za-z0-9_.])')
PATH_DIRECTIVE = re.compile(rb'^(?:include|use|with)[ \t\r]*"([^"]*)"')

def source_code(line):
    # SPEC §2 permits raw strings and exactly one byte in character literals.
    if b'"' not in line and b"'" not in line:
        return line.partition(b';')[0].strip(SOURCE_SPACE)
    for match in QUOTES_AND_COMMENTS.finditer(line):
        if match.group() == b';':
            return line[:match.start()].strip(SOURCE_SPACE)
        if match.end() - match.start() == 1:
            return None
    return line.strip(SOURCE_SPACE)

def overlay_path(path):
    # Match libfiat's lexical normalization for overlays only. Disk reads must
    # keep the original path because symlinks can change how '..' resolves.
    return os.path.normpath('/' + path.lstrip('/') if path.startswith('/') else path)

def uri_to_path(uri):
    if uri.startswith('file://'):
        return unquote(urlparse(uri).path)
    return uri

def path_to_uri(path):
    return 'file://' + os.path.abspath(path)

def read_msg():
    hdrs = {}
    while True:
        ln = sys.stdin.buffer.readline()
        if not ln:
            return None
        if ln in (b'\r\n', b'\n'):
            break
        k, _, v = ln.decode('ascii', errors='ignore').partition(':')
        hdrs[k.strip().lower()] = v.strip()
    n = int(hdrs.get('content-length', '0'))
    if n <= 0:
        return None
    body = sys.stdin.buffer.read(n)
    return json.loads(body.decode('utf-8'))

def write_msg(obj):
    body = json.dumps(obj, separators=(',', ':')).encode('utf-8')
    sys.stdout.buffer.write(f'Content-Length: {len(body)}\r\n\r\n'.encode('ascii') + body)
    sys.stdout.buffer.flush()

class FiatLSP:
    def __init__(self, fiat_bin=DEFAULT_FIAT):
        self.p = subprocess.Popen([fiat_bin, '--session'], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.docs = {}       # path -> text
        self.sources = {}    # normalized path -> bytes sent to --session
        self.last_bytes = {} # root -> bytes
        self.last_stats = {} # root -> dict
        self.last_hash = {}  # root -> source tree fingerprint of successful build
        self._file_cache = {} # path -> ((mtime_ns, size), (digest, child_paths) | None)

    def close(self):
        if self.p.poll() is None:
            self.p.terminate()
            self.p.wait()

    def session_put(self, path, text):
        b = text.encode('utf-8')
        self.p.stdin.write(f'PUT {path} {len(b)}\n'.encode() + b)
        self.p.stdin.flush()
        self.sources[overlay_path(path)] = b

    def _file_fingerprint(self, path):
        """Return (own_digest, child_paths) for one source file, or None if dynamic/unreadable."""
        text = self.sources.get(overlay_path(path))
        stat_key = None
        if text is None:
            try:
                st = os.stat(path)
                stat_key = (st.st_mtime_ns, st.st_size)
            except OSError:
                return None
            cached = self._file_cache.get(path)
            if cached is not None and cached[0] == stat_key:
                return cached[1]
            try:
                with open(path, 'rb') as source:
                    text = source.read()
            except OSError:
                return None
        h = hashlib.blake2b(digest_size=16)
        h.update(os.fsencode(path) + b'\0')
        children = []
        base_dir = os.path.dirname(path)
        for raw in text.split(b'\n'):
            line = raw.lstrip(SOURCE_SPACE)
            if not line or line.startswith(b';'):
                continue
            code = source_code(line)
            if code is None:
                if stat_key is not None:
                    self._file_cache[path] = (stat_key, None)
                return None
            if b'file' in code and FILE_WORD.search(re.sub(LITERAL, b' ', code)):
                if stat_key is not None:
                    self._file_cache[path] = (stat_key, None)
                return None
            h.update(b'S' + code + b'\n')
            if code.startswith((b'include', b'use', b'with')):
                directive = PATH_DIRECTIVE.match(code)
                if directive:
                    target = directive[1]
                    if not target or b'\0' in target:
                        if stat_key is not None:
                            self._file_cache[path] = (stat_key, None)
                        return None
                    children.append(os.path.join(base_dir, os.fsdecode(target)))
        res = (h.digest(), children)
        if stat_key is not None:
            self._file_cache[path] = (stat_key, res)
        return res

    def source_hash(self, path, depth=0):
        # Only ordinary source trees can use this cutoff. Resolve literal
        # source dependencies and defer dynamically opened files to the engine.
        if depth > 64:
            return None
        fp = self._file_fingerprint(path)
        if fp is None:
            return None
        own_digest, children = fp
        if not children:
            return own_digest
        h = hashlib.blake2b(digest_size=16)
        h.update(own_digest)
        for child in children:
            sub = self.source_hash(child, depth + 1)
            if sub is None:
                return None
            h.update(b'D' + sub)
        return h.digest()

    def session_build(self, root):
        signature = self.source_hash(root)
        if signature is not None and self.last_hash.get(root) == signature:
            stats = dict(self.last_stats[root], executed=0)
            self.last_stats[root] = stats
            return True, b'', stats
        self.p.stdin.write(f'BUILD {root}\n'.encode())
        self.p.stdin.flush()
        hdr = self.p.stdout.readline().decode().split()
        status, rds, cells, ex, reused, n = hdr[0], int(hdr[1]), int(hdr[2]), int(hdr[3]), int(hdr[4]), int(hdr[5])
        payload = self.p.stdout.read(n)
        stats = {'rounds': rds, 'cells': cells, 'executed': ex, 'reused': reused}
        self.last_stats[root] = stats
        self.last_hash.pop(root, None)
        if status == 'OK':
            self.last_bytes[root] = payload
            if signature is not None and signature == self.source_hash(root):
                self.last_hash[root] = signature
            return True, b'', stats
        return False, payload, stats

    def parse_diags(self, err_bytes, fallback_path):
        by_file = {fallback_path: []}
        for ln in err_bytes.decode('utf-8', errors='replace').splitlines():
            m = re.match(r'^([^:]+):(\d+):\s*(.*)$', ln.strip())
            if m:
                fp, lno, msg = os.path.abspath(m.group(1)), max(0, int(m.group(2)) - 1), m.group(3)
                by_file.setdefault(fp, []).append({
                    'range': {'start': {'line': lno, 'character': 0}, 'end': {'line': lno, 'character': 80}},
                    'severity': 1, 'source': 'fiat', 'message': msg,
                })
            elif ln.strip():
                by_file[fallback_path].append({
                    'range': {'start': {'line': 0, 'character': 0}, 'end': {'line': 0, 'character': 1}},
                    'severity': 1, 'source': 'fiat', 'message': ln.strip(),
                })
        return by_file

    def index_doc(self, path):
        """Extract labels, lets, rules, and their preceding @says/@from annotations."""
        text = self.docs.get(path)
        if text is None and os.path.exists(path):
            text = open(path, errors='replace').read()
        if text is None:
            return [], {}
        syms = []
        docs = {}
        notes = []
        for idx, raw in enumerate(text.splitlines()):
            s = raw.strip()
            if not s or s.startswith(';'):
                continue
            if s.startswith('@'):
                notes.append(s)
                continue
            m_rule = re.match(r'^rule\s+([A-Za-z_][A-Za-z0-9_.]*)', s)
            m_let = re.match(r'^let\s+([A-Za-z_][A-Za-z0-9_.]*)', s)
            m_lbl = re.match(r'^([A-Za-z_.][A-Za-z0-9_.]*):', s)
            name = None; kind = 12
            if m_rule: name, kind = m_rule.group(1), 12
            elif m_let: name, kind = m_let.group(1), 14
            elif m_lbl: name, kind = m_lbl.group(1), 13
            if name:
                syms.append({
                    'name': name, 'kind': kind,
                    'location': {
                        'uri': path_to_uri(path),
                        'range': {'start': {'line': idx, 'character': 0}, 'end': {'line': idx, 'character': len(raw)}},
                    }
                })
                docs[name] = (path, idx, s, list(notes))
            notes = []
        return syms, docs

    def word_at(self, path, line, ch):
        text = self.docs.get(path, '')
        lines = text.splitlines()
        if line < 0 or line >= len(lines):
            return ''
        s = lines[line]
        lo = min(ch, len(s))
        hi = lo
        while lo > 0 and re.match(r'[A-Za-z0-9_.]', s[lo - 1]): lo -= 1
        while hi < len(s) and re.match(r'[A-Za-z0-9_.]', s[hi]): hi += 1
        return s[lo:hi]

    def publish_build(self, path):
        ok, err, st = self.session_build(path)
        diags = self.parse_diags(err, path) if not ok else {path: []}
        for fp, dlist in diags.items():
            write_msg({'jsonrpc': '2.0', 'method': 'textDocument/publishDiagnostics',
                       'params': {'uri': path_to_uri(fp), 'diagnostics': dlist}})

    def run(self):
        try:
            while True:
                msg = read_msg()
                if msg is None:
                    break
                mid = msg.get('id')
                meth = msg.get('method', '')
                params = msg.get('params') or {}

                if meth == 'initialize':
                    write_msg({'jsonrpc': '2.0', 'id': mid, 'result': {
                        'capabilities': {
                            'textDocumentSync': 1,
                            'hoverProvider': True,
                            'definitionProvider': True,
                            'documentSymbolProvider': True,
                        },
                        'serverInfo': {'name': 'fiat-lsp', 'version': '0.1'},
                    }})
                elif meth == 'textDocument/didOpen':
                    td = params['textDocument']
                    path = os.path.abspath(uri_to_path(td['uri']))
                    self.docs[path] = td['text']
                    self.session_put(path, td['text'])
                    self.publish_build(path)
                elif meth == 'textDocument/didChange':
                    td = params['textDocument']
                    path = os.path.abspath(uri_to_path(td['uri']))
                    changes = params.get('contentChanges') or []
                    if changes:
                        text = changes[-1]['text']
                        self.docs[path] = text
                        self.session_put(path, text)
                        self.publish_build(path)
                elif meth == 'textDocument/hover':
                    path = os.path.abspath(uri_to_path(params['textDocument']['uri']))
                    pos = params['position']
                    w = self.word_at(path, pos['line'], pos['character'])
                    _, docs = self.index_doc(path)
                    info = docs.get(w)
                    if info:
                        fp, lno, decl, notes = info
                        md = f'```fiat\n{decl}\n```'
                        if notes:
                            md += '\n\n' + '\n'.join(notes)
                        res = {'contents': {'kind': 'markdown', 'value': md}}
                    elif path in self.last_stats:
                        st = self.last_stats[path]
                        sz = len(self.last_bytes.get(path, b''))
                        res = {'contents': {'kind': 'markdown', 'value': f'`{os.path.basename(path)}`: {sz} bytes, rounds={st["rounds"]}, executed={st["executed"]}, reused={st["reused"]}'}}
                    else:
                        res = None
                    write_msg({'jsonrpc': '2.0', 'id': mid, 'result': res})
                elif meth == 'textDocument/definition':
                    path = os.path.abspath(uri_to_path(params['textDocument']['uri']))
                    pos = params['position']
                    w = self.word_at(path, pos['line'], pos['character'])
                    _, docs = self.index_doc(path)
                    info = docs.get(w)
                    res = None
                    if info:
                        fp, lno, _, _ = info
                        res = {'uri': path_to_uri(fp),
                               'range': {'start': {'line': lno, 'character': 0}, 'end': {'line': lno, 'character': 0}}}
                    write_msg({'jsonrpc': '2.0', 'id': mid, 'result': res})
                elif meth == 'textDocument/documentSymbol':
                    path = os.path.abspath(uri_to_path(params['textDocument']['uri']))
                    syms, _ = self.index_doc(path)
                    write_msg({'jsonrpc': '2.0', 'id': mid, 'result': syms})
                elif meth == 'shutdown':
                    write_msg({'jsonrpc': '2.0', 'id': mid, 'result': None})
                elif meth == 'exit':
                    break
        finally:
            self.close()

if __name__ == '__main__':
    fiat_bin = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_FIAT
    FiatLSP(fiat_bin).run()
