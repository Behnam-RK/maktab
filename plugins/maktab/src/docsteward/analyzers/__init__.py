from __future__ import annotations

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


__all__ = ['commentrules', 'comments', 'findings_for', 'lex', 'lexers', 'python', 'treesitter']
