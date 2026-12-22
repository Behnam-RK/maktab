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


def _docstring_spans(source: str) -> list[tuple[int, int]]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    spans = []
    for node in ast.walk(tree):
        if isinstance(node, _DOCUMENTED) and node.body:
            first = node.body[0]
            if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                spans.append((first.lineno, first.end_lineno or first.lineno))
    return spans


def python(source: str) -> Lexed | None:
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, SyntaxError):
        return None
    comments: list[Comment] = []
    code: set[int] = set()
    for tok in tokens:
        line = tok.start[0]
        if tok.type == tokenize.COMMENT:
            if not (line == 1 and tok.string.startswith('#!')):
                comments.append(Comment(line, line, tok.string[1:], line in code))
        elif tok.type not in _LAYOUT:
            code.update(range(line, tok.end[0] + 1))
    for start, end in _docstring_spans(source):
        comments.append(Comment(start, end, '', False, doc=True))
        code.difference_update(range(start, end + 1))
    comments.sort()
    return Lexed(comments, frozenset(code))


BLOCK_SCALAR_RE = re.compile(r'(?:^|[:\s-])\s*[|>][-+0-9]*\s*(?:#.*)?$')
# A YAML quote opens a scalar only where a scalar starts; `it's` in a plain scalar is text.
YAML_SCALAR_START = ':-[{,'


class _Scan:
    """One left-to-right pass over a `#`-family file, carrying quotes, heredocs, YAML block
    scalars and HCL block comments across lines."""

    def __init__(self, lang: str):
        self.lang = lang
        self.quote = ''
        self.heredoc: str | None = None
        self.block_indent: int | None = None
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
            indent = len(line) - len(line.lstrip())
            if not line.strip() or indent > self.block_indent:
                if line.strip():
                    self.code.add(lineno)
                return True
            self.block_indent = None
        return False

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
            if self.quote:
                if ch == '\\' and self.quote != "'":
                    i += 2
                    continue
                if ch == self.quote:
                    self.quote = ''
                has_code = True
                i += 1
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
                self.quote = ch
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
            if BLOCK_SCALAR_RE.search(line) and not self.quote:
                self.block_indent = len(line) - len(line.lstrip())
            return
        tag = _heredoc_tag(line, '#')
        if tag is not None and any(rest.strip() == tag for rest in lines[lineno:]):
            self.heredoc = tag


def hashed(source: str, lang: str) -> Lexed:
    return _Scan(lang).run(source)
