from __future__ import annotations

import ast
import io
import re
import tokenize
from typing import NamedTuple

from ..markdown import split_lines
from .comments import _heredoc_tag


class Comment(NamedTuple):
    line: int
    end: int
    body: str  # the text inside the markers
    trailing: bool  # code comes before it on its first line
    doc: bool = False  # a docstring or doc comment


# What the comment rules and comment_share read from a file: its comments, and the lines
# that hold code. A shebang is neither.
class Lexed(NamedTuple):
    comments: list[Comment]
    code_lines: frozenset[int]


HASH_FAMILY = {'.sh': 'sh', '.bash': 'sh', '.zsh': 'sh', '.yaml': 'yaml', '.yml': 'yaml',
               '.tf': 'tf', '.tfvars': 'tf'}

_LAYOUT = {tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}
_DOCUMENTED = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


Position = tuple[int, int]  # (line, column in characters), as tokenize gives it


def _docstring_spans(source: str) -> list[tuple[Position, Position]]:
    try:
        tree = ast.parse(source)
    except (SyntaxError, MemoryError, RecursionError):  # deep nesting overflows the parser
        return []
    lines = io.StringIO(source).readlines()  # the lines ast and tokenize number

    def at(line: int, byte: int) -> Position:  # ast counts UTF-8 bytes, tokenize characters
        return line, len(lines[line - 1].encode()[:byte].decode(errors='ignore'))

    spans = []
    for node in ast.walk(tree):
        if isinstance(node, _DOCUMENTED) and node.body:
            first = node.body[0]
            if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                spans.append((at(first.lineno, first.col_offset),
                              at(first.end_lineno or first.lineno, first.end_col_offset or 0)))
    return spans


def python(source: str) -> Lexed | None:
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, SyntaxError):
        return None
    spans = _docstring_spans(source)
    comments = [Comment(start[0], end[0], '', False, doc=True) for start, end in spans]
    code: set[int] = set()
    ends = dict(spans)  # a docstring's first token → where its last ends
    doc_end: Position = (0, 0)
    for tok in tokens:
        line = tok.start[0]
        # A docstring's span starts at its first token, which is `(` when it is wrapped.
        doc_end = ends.get(tok.start, doc_end)
        if tok.type == tokenize.COMMENT:
            if not (line == 1 and tok.string.startswith('#!')):
                comments.append(Comment(line, line, tok.string[1:], line in code))
        elif tok.type == tokenize.STRING and tok.end <= doc_end:
            continue  # a docstring is a comment; code on its lines still counts
        elif tok.type not in _LAYOUT:
            code.update(range(line, tok.end[0] + 1))
    comments.sort()
    return Lexed(comments, frozenset(code))


# One way to start per run of blanks, so a long run is not rescanned from each blank.
BLOCK_SCALAR_RE = re.compile(r'(?:^|[:-]|(?<!\s)\s)\s*[|>][-+0-9]*\s*(?:#.*)?$')
# Where a YAML line's node starts: past its indent and any `- ` sequence entries.
YAML_NODE_RE = re.compile(r'^\s*(?:-\s+)*')
# Strings and what nests inside them, by what opens them: `$'..'` is bash's escaping quote;
# `${..}`, `%{..}` (HCL) and `$(..)` (shell) hold code, quotes included, inside a string.
STRINGS = ('"', "'", "$'")
NESTS = {'tf': ('${', '%{'), 'sh': ('${', '$(')}
CLOSES = {'{': '}', '(': ')'}
# A YAML quote opens a scalar only where a scalar starts; `it's` in a plain scalar is text.
YAML_SCALAR_START = ':-[{,'


class _Scan:
    """One left-to-right pass over a `#`-family file, carrying quotes, heredocs, YAML block
    scalars and HCL block comments across lines."""

    def __init__(self, lang: str):
        self.lang = lang
        self.stack: list[str] = []  # open strings and interpolations, innermost last
        self.heredoc: str | None = None
        # A YAML block scalar: its parent's column, then its content's once a line sets it.
        self.block_indent: int | None = None
        self.block_content: int | None = None
        self.block_comment: tuple[int, list[str], bool] | None = None
        self.comments: list[Comment] = []
        self.code: set[int] = set()

    def run(self, source: str) -> Lexed:
        lines = split_lines(source)
        for lineno, line in enumerate(lines, start=1):
            if lineno == 1 and line.startswith('#!'):
                continue
            self.line(lineno, line, lines)
        if self.block_comment is not None:
            start, parts, trailing = self.block_comment
            self.comments.append(Comment(start, len(lines), '\n'.join(parts), trailing))
        self.comments.sort()
        return Lexed(self.comments, frozenset(self.code))

    def _opaque(self, lineno: int, line: str) -> bool:
        """A heredoc body or YAML block-scalar line: code, and never a comment."""
        if self.heredoc is not None:
            self.code.add(lineno)
            if line.strip() == self.heredoc:
                self.heredoc = None
            return True
        if self.block_indent is not None:
            if not line.strip():
                return True
            indent = len(line) - len(line.lstrip())
            if self.block_content is None and indent > self.block_indent:
                self.block_content = indent
            if self.block_content is not None and indent >= self.block_content:
                self.code.add(lineno)
                return True
            self.block_indent = self.block_content = None
        return False

    def _in_context(self, line: str, i: int) -> int:
        """Step through a string or an interpolation; how far the step went."""
        top, ch = self.stack[-1], line[i]
        if top in STRINGS:
            if ch == '\\' and top != "'":
                return 2
            if ch == top[-1]:
                self.stack.pop()
                return 1
            nested = next((o for o in NESTS.get(self.lang, ()) if line.startswith(o, i)), None)
            if top == '"' and nested:
                self.stack.append(nested[1])
                return 2
            return 1
        if top == '(' and ch == '#' and (i == 0 or line[i - 1].isspace()):
            return len(line) - i  # a comment inside $(..): its quotes are prose
        if ch == CLOSES[top]:
            self.stack.pop()
        elif ch == top:
            self.stack.append(top)
        elif ch in '"\'':
            self.stack.append(ch)
        return 1

    def line(self, lineno: int, line: str, lines: list[str]) -> None:
        if self._opaque(lineno, line):
            return
        i, n = 0, len(line)
        if self.block_comment is not None:
            close = line.find('*/')
            if close < 0:
                self.block_comment[1].append(line)
                return
            start, parts, trailing = self.block_comment
            parts.append(line[:close])
            self.comments.append(Comment(start, lineno, '\n'.join(parts), trailing))
            self.block_comment = None
            i = close + 2
        has_code = False
        while i < n:
            ch = line[i]
            if self.stack:
                i += self._in_context(line, i)
                has_code = True
                continue
            opener = self._comment_at(line, i)
            if opener == '/*':
                close = line.find('*/', i + 2)
                if close < 0:
                    self.block_comment = (lineno, [line[i + 2:]], has_code)
                    break
                self.comments.append(Comment(lineno, lineno, line[i + 2:close], has_code))
                i = close + 2
                continue
            if opener:
                self.comments.append(Comment(lineno, lineno, line[i + len(opener):], has_code))
                break
            if ch in '"\'' and self._opens_quote(line, i):
                dollar = ch == "'" and self.lang == 'sh' and line[i - 1:i] == '$'
                self.stack.append("$'" if dollar else ch)
            elif ch == '\\' and self.lang == 'sh':
                i += 1
            if not ch.isspace():
                has_code = True
            i += 1
        if has_code:
            self.code.add(lineno)
            self._after_code(line, lineno, lines)

    def _comment_at(self, line: str, i: int) -> str:
        ch = line[i]
        if self.lang == 'tf':
            if ch == '#':
                return '#'
            if line.startswith('//', i):
                return '//'
            return '/*' if line.startswith('/*', i) else ''
        # In shell and YAML a `#` opens a comment only at the start of a word: `${#x}`,
        # `a#b` and `http://x/#y` are text.
        return '#' if ch == '#' and (i == 0 or line[i - 1].isspace()) else ''

    def _opens_quote(self, line: str, i: int) -> bool:
        if self.lang != 'yaml':
            return True
        before = line[:i].rstrip()
        return not before or before[-1] in YAML_SCALAR_START

    def _after_code(self, line: str, lineno: int, lines: list[str]) -> None:
        if self.lang == 'yaml':
            if BLOCK_SCALAR_RE.search(line) and not self.stack:
                node = YAML_NODE_RE.match(line).group()
                # `- |`: the scalar is the entry itself, so its parent is the dash's column.
                entry = '-' in node and line[len(node):len(node) + 1] in '|>'
                self.block_indent = len(node.rstrip()) - 1 if entry else len(node)
            return
        tag = _heredoc_tag(line, '#')
        if tag is not None and any(rest.strip() == tag for rest in lines[lineno:]):
            self.heredoc = tag


def hashed(source: str, lang: str) -> Lexed:
    return _Scan(lang).run(source)
