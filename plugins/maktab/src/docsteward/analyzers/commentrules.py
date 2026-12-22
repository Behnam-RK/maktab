from __future__ import annotations

import re

from ..config import Config
from ..findings import Finding
from .lexers import Comment, Lexed


# A suppression's rule list, then its reason. A reason is any text left once separators
# are stripped; eslint's own syntax puts it after ` -- `.
SUPPRESSIONS = (
    re.compile(r'\bnoqa(?::\s*[A-Z]+[0-9]+(?:[\s,]+[A-Z]+[0-9]+)*)?(?P<rest>.*)'),
    re.compile(r'\b(?:type|ty|pyright|mypy):\s*ignore(?:\[[^\]]*\])?(?P<rest>.*)'),
    re.compile(r'\bpylint:\s*disable(?:-next)?=[\w,-]+(?P<rest>.*)'),
    re.compile(r'\bnosec(?:\s+B\d+(?:[\s,]+B\d+)*)?(?P<rest>.*)'),
    re.compile(r'\bshellcheck\s+disable=[\w,]+(?P<rest>.*)'),
    re.compile(r'\btflint-ignore:\s*[\w,]+(?P<rest>.*)'),
    re.compile(r'@ts-(?:ignore|expect-error)(?P<rest>.*)'),
)
ESLINT_RE = re.compile(r'\beslint-disable(?:-next-line|-line)?\b(?P<rest>.*)')
SEPARATORS = ' \t—–-:;,#'

BANNER_CHARS = r'[-=*#~_+]|[\u2500-\u257f]'
# A rule of 4+ of one character, or of box-drawing characters, alone or before a title. A
# boxed header is caught by its top and bottom; a line that is only a title is no banner.
BANNER_RES = (
    re.compile(rf'^\+?(?P<c>{BANNER_CHARS})(?P=c){{3,}}\+?$'),
    re.compile(r'^[\u2500-\u257f]{4,}$'),
    re.compile(rf'^(?P<c>{BANNER_CHARS})(?P=c){{3,}}\s+\S.*$'),
)


def is_directive(body: str, patterns: list[str]) -> bool:
    text = body.strip()
    return any(re.match(pattern, text) for pattern in patterns)


def _missing_reason(body: str) -> str | None:
    eslint = ESLINT_RE.search(body)
    if eslint:
        reason = eslint.group('rest').partition(' -- ')[2] if ' -- ' in eslint.group('rest') \
            else ''
        return None if reason.strip() else eslint.group(0).split()[0]
    for pattern in SUPPRESSIONS:
        found = pattern.search(body)
        if found:
            return None if found.group('rest').strip(SEPARATORS) else found.group(0).strip()
    return None


def _strip_block(line: str) -> str:
    return line.strip().removeprefix('*').strip() if line.strip().startswith('*') else line.strip()


def is_banner(comment: Comment) -> bool:
    if comment.trailing or comment.doc:
        return False
    lines = [_strip_block(line) for line in comment.body.splitlines()] or ['']
    return any(any(r.match(text) for r in BANNER_RES) for text in lines if text)


def findings_for(rel: str, lexed: Lexed, config: Config) -> list[Finding]:
    out: list[Finding] = []
    trailing = config.rule('trailing-prose', rel)
    if trailing.on:
        out += [
            Finding(rel, c.line, trailing.id, trailing.severity,
                    'trailing comment — put it on the line above, or make it a directive')
            for c in lexed.comments
            if c.trailing and not c.doc
            and not is_directive(c.body, trailing.opts['directives'])
        ]
    suppression = config.rule('suppression-needs-reason', rel)
    if suppression.on:
        for c in lexed.comments:
            directive = None if c.doc else _missing_reason(c.body)
            if directive:
                out.append(Finding(rel, c.line, suppression.id, suppression.severity,
                                   f'`{directive}` has no reason — add one after it'))
    banner = config.rule('banner', rel)
    if banner.on:
        out += [
            Finding(rel, c.line, banner.id, banner.severity,
                    'decorative separator comment — a heading or nothing')
            for c in lexed.comments if is_banner(c)
        ]
    return out
