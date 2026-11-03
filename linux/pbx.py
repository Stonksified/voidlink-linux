"""Minimal reader for Xcode project.pbxproj files (old-style ASCII plists)."""
import os
import re

_TOK = re.compile(r'''
    \s+ | //[^\n]* | /\*.*?\*/
  | (?P<punct>[{}()=;,])
  | "(?P<q>(?:[^"\\]|\\.)*)"
  | (?P<w>[^\s{}()=;,"]+)
''', re.S | re.X)
_ESC = re.compile(r'\\(.)', re.S)


def _tokens(s):
    pos = 0
    while pos < len(s):
        m = _TOK.match(s, pos)
        if not m:
            raise ValueError(f'pbx parse error at {pos}: {s[pos:pos+40]!r}')
        pos = m.end()
        if m['punct']:
            yield ('p', m['punct'])
        elif m['q'] is not None:
            yield ('s', _ESC.sub(lambda e: {'n': '\n', 't': '\t'}.get(e[1], e[1]), m['q']))
        elif m['w']:
            yield ('s', m['w'])


def _value(t, it):
    if t == ('p', '{'):
        d = {}
        while True:
            k = next(it)
            if k == ('p', '}'):
                return d
            next(it)  # =
            d[k[1]] = _value(next(it), it)
            next(it)  # ;
    if t == ('p', '('):
        a = []
        while True:
            k = next(it)
            if k == ('p', ')'):
                return a
            a.append(_value(k, it))
            k = next(it)
            if k == ('p', ')'):
                return a
    return t[1]


class Project:
    def __init__(self, path):
        """path is the .xcodeproj directory."""
        self.root = os.path.dirname(os.path.abspath(path))
        s = open(os.path.join(path, 'project.pbxproj'), encoding='utf-8', errors='replace').read()
        s = s.split('\n', 1)[1] if s.startswith('// !$') else s
        it = _tokens(s)
        self.plist = _value(next(it), it)
        self.objects = self.plist['objects']
        self.parent = {}
        for oid, o in self.objects.items():
            for child in o.get('children', []) if isinstance(o, dict) else []:
                self.parent[child] = oid
        self.main = self.objects[self.plist['rootObject']]

    def path_of(self, oid):
        """Project-relative path for a file reference or group, or None if SDK-relative."""
        o = self.objects[oid]
        tree = o.get('sourceTree', '<group>')
        p = o.get('path', '')
        if tree == 'SOURCE_ROOT':
            return p
        if tree != '<group>':
            return None
        par = self.parent.get(oid)
        if par is None:
            return p
        base = self.path_of(par)
        if base is None:
            return None
        return os.path.normpath(os.path.join(base, p)) if p or base else ''

    def target(self, name):
        for tid in self.main['targets']:
            t = self.objects[tid]
            if t.get('name') == name:
                return t
        raise KeyError(name)

    def phase(self, target, isa):
        for pid in target['buildPhases']:
            if self.objects[pid]['isa'] == isa:
                return self.objects[pid]
        return None

    def phase_files(self, target, isa):
        """Yield (path, per-file compiler flags) for a phase. path is None when unresolvable."""
        ph = self.phase(target, isa)
        for bid in ph.get('files', []) if ph else []:
            bf = self.objects[bid]
            ref = bf.get('fileRef')
            if ref is None:  # Swift package product
                continue
            flags = bf.get('settings', {}).get('COMPILER_FLAGS', '')
            yield ref, flags
