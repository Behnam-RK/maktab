from __future__ import annotations

import pytest
from helpers import rules

from docsteward.analyzers import commentrules, findings_for, lex, lexers
from docsteward.analyzers.lexers import Comment
from docsteward.config import Config


def comments(lexed):
    return [(c.line, c.end, c.body.strip(), c.trailing, c.doc) for c in lexed.comments]


# --- python --------------------------------------------------------------------


def test_python_comments_docstrings_and_code_lines():
    lexed = lexers.python('#!/usr/bin/env python\n"""Mod."""\nx = 1  # one\n# own\n')
    assert comments(lexed) == [(2, 2, '', False, True), (3, 3, 'one', True, False),
                               (4, 4, 'own', False, False)]
    assert lexed.code_lines == {3}


def test_python_that_does_not_tokenize_has_no_lexing():
    assert lexers.python('x = (\n') is None


def test_python_that_tokenizes_but_does_not_parse_keeps_its_comments():
    lexed = lexers.python('x = = 1  # c\n')
    assert comments(lexed) == [(1, 1, 'c', True, False)]


# --- the # family --------------------------------------------------------------


def test_shell_heredoc_body_is_code_and_ends_at_its_tag():
    lexed = lexers.hashed('cat <<EOF\n# body\nEOF\n# after\n', 'sh')
    assert comments(lexed) == [(4, 4, 'after', False, False)]
    assert lexed.code_lines == {1, 2, 3}


def test_shell_escapes_and_quotes_hide_a_hash():
    lexed = lexers.hashed('echo \\# "a \\" # b" \'c # d\' # real\n', 'sh')
    assert comments(lexed) == [(1, 1, 'real', True, False)]


def test_yaml_block_scalar_holds_text_until_it_dedents():
    lexed = lexers.hashed('a: |\n  # text\n\n  more\nb: 1 # c\n', 'yaml')
    assert comments(lexed) == [(5, 5, 'c', True, False)]
    assert lexed.code_lines == {1, 2, 4, 5}


def test_yaml_quote_opens_only_where_a_scalar_starts():
    lexed = lexers.hashed("a: it's # c\nb: 'x # y' # d\n", 'yaml')
    assert comments(lexed) == [(1, 1, 'c', True, False), (2, 2, 'd', True, False)]


def test_terraform_line_and_block_comments():
    lexed = lexers.hashed(
        'a = "x # y" // tail\n/* one */ b = 1\nc = 2 /* open\nmid\nclose */ d = 3\n/* eof\n',
        'tf')
    assert comments(lexed) == [
        (1, 1, 'tail', True, False), (2, 2, 'one', False, False),
        (3, 5, 'open\nmid\nclose', True, False), (6, 6, 'eof', False, False),
    ]
    assert lexed.code_lines == {1, 2, 3, 5}


def test_lex_honours_the_kill_switches():
    off = Config({'python': {'enabled': False}, 'comments': {'enabled': False}})
    assert lex('a.py', 'x = 1\n', off) is None
    assert lex('a.sh', 'x=1\n', off) is None
    assert lex('a.go', 'x := 1\n', Config()) is None


# --- rules ---------------------------------------------------------------------


@pytest.mark.parametrize('body, missing', [
    (' noqa: BLE001', 'noqa: BLE001'),
    (' noqa: BLE001 — reason', None),
    (' type: ignore[arg-type]', 'type: ignore[arg-type]'),
    (' ty: ignore[x]  # the stub is wrong', None),
    (' eslint-disable-line no-console', 'eslint-disable-line'),
    (' eslint-disable-next-line no-console -- logging is the point', None),
    (' @ts-ignore', '@ts-ignore'),
    (' @ts-expect-error the types lag', None),
    (' shellcheck disable=SC2034', 'shellcheck disable=SC2034'),
    (' just prose', None),
])
def test_a_suppression_needs_a_reason(body, missing):
    assert commentrules._missing_reason(body) == missing


@pytest.mark.parametrize('body, banner', [
    (' -----', True), (' ==== Title ====', True), ('######', True), (' ┌────┐', True),
    (' +------+', True), (' ---', False), (' Title', False), (' a -- b', False),
    ('\n * ====\n ', True),
])
def test_banner(body, banner):
    assert commentrules.is_banner(Comment(1, 1, body, False)) is banner


def test_a_trailing_or_doc_comment_is_never_a_banner():
    assert not commentrules.is_banner(Comment(1, 1, ' -----', True))
    assert not commentrules.is_banner(Comment(1, 1, ' -----', False, doc=True))


def test_rules_report_only_what_is_on():
    lexed = lexers.python('x = 1  # prose\n# -----\ny = 2  # noqa: E1\n')
    assert commentrules.findings_for('a.py', lexed, Config()) == []
    found = commentrules.findings_for('a.py', lexed, rules(trailing_prose='warn'))
    assert [f.line for f in found] == [1]


def test_a_directive_pattern_list_is_configurable():
    config = Config({'rules': {'trailing-prose': {'severity': 'warn', 'directives': ['keep:']}}})
    found = findings_for('a.py', 'x = 1  # keep: me\ny = 2  # noqa: E1\n', None, config)
    assert [f.line for f in found] == [2]


def test_a_file_tahrir_does_not_lex_gets_no_comment_rules():
    found = findings_for('a.go', 'x := 1 // tail\n', None, rules(trailing_prose='warn'))
    assert found == []
