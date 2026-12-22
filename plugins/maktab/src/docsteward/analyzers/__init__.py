from __future__ import annotations

import re
from pathlib import PurePosixPath

from ..config import Config
from ..findings import Finding
from . import commentrules, comments, lexers, python, treesitter


# Suffix to analyzer. This was an if/else because the two entry points had
# different arity — only the Python one took a baseline — so a table could not
# hold them.
BY_SUFFIX = {suffix: python.findings_for for suffix in ('.py', '.pyi')}
DEFAULT = comments.findings_for


# PurePosixPath, not a hand-rolled rsplit: `.github/workflows/release` has a dot
# in a directory and no extension on the file, which split into the "suffix"
# `.github/workflows/release`. The comment analyzer asks the same question.
def findings_for(
    rel: str, source: str, baseline: str | None, config: Config
) -> list[Finding]:
    lexed: lexers.Lexed | None = None
    grammar = treesitter.grammar_for(rel, config)
    if grammar:
        parsed = treesitter.parse(source, grammar)
        out = treesitter.findings_for(rel, grammar, parsed, config)
        lexed = parsed.lexed
    else:
        out = BY_SUFFIX.get(PurePosixPath(rel).suffix, DEFAULT)(rel, source, baseline, config)
    if any(config.rule(rule, rel).on for rule in COMMENT_RULES):
        lexed = lexed or lex(rel, source, config)
        if lexed is not None:
            out += commentrules.findings_for(rel, lexed, config)
    return out


COMMENT_RULES = ('trailing-prose', 'suppression-needs-reason', 'banner')
LICENSE_RE = re.compile(r'copyright|licen[cs]e|spdx', re.IGNORECASE)


# The file's first comments, one adjacent run before any code, if they hold a licence.
def _license_header(lexed: lexers.Lexed) -> list[lexers.Comment]:
    first_code = min(lexed.code_lines, default=None)
    run: list[lexers.Comment] = []
    for c in lexed.comments:
        if c.doc or (first_code is not None and c.line > first_code) or (
                run and c.line != run[-1].end + 1):
            break
        run.append(c)
    return run if any(LICENSE_RE.search(c.body) for c in run) else []


def _comment_lines(lexed: lexers.Lexed, directives: list[str]) -> set[int]:
    header = set(_license_header(lexed))
    lines: set[int] = set()
    for c in lexed.comments:
        if c in header or commentrules.is_directive(c.body, directives):
            continue
        lines.update(range(c.line, c.end + 1))
    return lines


# Per [[comment_share]] package: comment lines over code lines, across the files tahrir lexes.
def comment_share_findings(code: list[tuple[str, str]], config: Config) -> list[Finding]:
    rule = config.rule('comment-share')
    if not rule.on or not config.comment_share:
        return []
    directives = config.rule('trailing-prose').opts['directives']
    lexed = {rel: lex(rel, source, config) for rel, source in code}
    out: list[Finding] = []
    for entry in config.comment_share:
        prefix = entry['package'].rstrip('/')
        comments = lines = 0
        for rel, found in lexed.items():
            if found is not None and (rel == prefix or rel.startswith(prefix + '/')):
                comments += len(_comment_lines(found, directives))
                lines += len(found.code_lines)
        share = comments / lines if lines else 0.0
        if share > entry['max']:
            out.append(Finding(entry['package'], 1, rule.id, rule.severity,
                               f'{comments} comment lines per {lines} code lines '
                               f'({share:.2f}, max {entry["max"]})'))
    return out


# The comments of a file whose language tahrir parses, or None. Python honours its kill
# switch, as its analyzer does.
def lex(rel: str, source: str, config: Config) -> lexers.Lexed | None:
    grammar = treesitter.grammar_for(rel, config)
    if grammar:
        return treesitter.parse(source, grammar).lexed
    suffix = PurePosixPath(rel).suffix
    if suffix in BY_SUFFIX:
        return lexers.python(source) if config.python_enabled else None
    lang = lexers.HASH_FAMILY.get(suffix)
    return lexers.hashed(source, lang) if lang and config.comments_enabled else None


__all__ = ['comment_share_findings', 'commentrules', 'comments', 'findings_for', 'lex', 'lexers',
           'python', 'treesitter']
