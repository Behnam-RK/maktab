from __future__ import annotations

import pytest
from helpers import rules

from docsteward.analyzers import comment_share_findings, commentrules, findings_for, lex, lexers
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


# --- comment_share -------------------------------------------------------------

def share(files):
    config = Config({'comment_share': [{'package': 'p', 'max': 0.0}]})
    return comment_share_findings([(f'p/{rel}', text) for rel, text in files.items()], config)


def test_a_license_header_shebang_and_directives_do_not_count():
    [finding] = share({'a.sh': '#!/bin/sh\n# Copyright 2026 Someone\n# SPDX: MIT\nx=1\n'
                               'y=2 # shellcheck disable=SC1 -- because\n# real\n'})
    assert finding.message == '1 comment lines per 2 code lines (0.50, max 0.0)'


def test_a_header_without_a_licence_counts():
    [finding] = share({'a.py': '# about this module\nx = 1\n'})
    assert finding.message.startswith('1 comment lines per 1 code lines')


def test_a_file_of_only_comments_and_files_outside_the_package():
    # No code lines: no share, rather than a division by zero.
    assert share({'a.py': '# only\n'}) == []
    config = Config({'comment_share': [{'package': 'p', 'max': 0.0}]})
    assert comment_share_findings([('q/a.py', '# c\nx = 1\n'), ('p/b.go', '// c\n')],
                                  config) == []


def test_comment_share_is_quiet_when_off_or_unconfigured():
    config = Config({'comment_share': [{'package': 'p', 'max': 0.0}],
                     'rules': {'comment-share': {'severity': 'off'}}})
    assert comment_share_findings([('p/a.py', '# c\nx = 1\n')], config) == []
    assert comment_share_findings([('p/a.py', '# c\nx = 1\n')], Config()) == []


# --- round-1 review regressions ----------------------------------------------------


def test_hcl_interpolation_holds_quotes_and_slashes():
    lexed = lexers.hashed('url = "${var.e == "prod" ? "https://a" : "b"}" # c\n'
                          'y = "${replace(x, "#", "")}"\nz = "%{if a}#%{endif}"\n'
                          'm = "${merge({ a = "#" }, b)}" // d\n', 'tf')
    assert comments(lexed) == [(1, 1, 'c', True, False), (4, 4, 'd', True, False)]
    assert lexed.code_lines == {1, 2, 3, 4}


def test_yaml_block_scalar_in_a_sequence_entry_ends_at_the_key_column():
    lexed = lexers.hashed('jobs:\n  - run: |\n      echo a # not\n\n    # explain env\n'
                          '    env:\n      A: 1 # trailing\n', 'yaml')
    assert comments(lexed) == [(5, 5, 'explain env', False, False),
                               (7, 7, 'trailing', True, False)]
    assert lexed.code_lines == {1, 2, 3, 6, 7}


def test_an_empty_yaml_block_scalar_ends_at_once():
    lexed = lexers.hashed('a: |\nb: 1 # c\n', 'yaml')
    assert comments(lexed) == [(2, 2, 'c', True, False)]


def test_bash_ansi_c_quotes_and_substitutions_in_quotes():
    lexed = lexers.hashed("echo $'a\\'b' # c\nx=1\n# real\n"
                          'echo "$(echo "a # b" | tr \'(\' x)" # t\n', 'sh')
    assert comments(lexed) == [(1, 1, 'c', True, False), (3, 3, 'real', False, False),
                               (4, 4, 't', True, False)]


def test_code_sharing_a_line_with_a_docstring_is_code():
    lexed = lexers.python('def f(): """one"""\ndef é(): """two""" "more"\n')
    assert comments(lexed) == [(1, 1, '', False, True), (2, 2, '', False, True)]
    assert lexed.code_lines == {1, 2}
    assert lexers.python('"""Only a docstring."""\n').code_lines == frozenset()


def test_only_a_leading_license_run_is_skipped():
    # The docstring and the note after the header count; a later licence mention doesn't
    # make them a header.
    [finding] = share({'a.py': '# Copyright 2026 Someone\n# SPDX: MIT\n"""Doc."""\n'
                               '# note\nx = 1\n# the licence is MIT\n'})
    assert finding.message == '3 comment lines per 1 code lines (3.00, max 0.0)'
    [finding] = share({'b.py': '# note\n\n# Copyright\nx = 1\n'})
    assert finding.message == '2 comment lines per 1 code lines (2.00, max 0.0)'


@pytest.mark.parametrize('body, missing', [
    (' noqa: E501  # type: ignore[x]', 'noqa: E501'),
    (' type: ignore[x]  # noqa: E501 long url', 'type: ignore[x]'),
    (' noqa: E501 — long url  # type: ignore[x] — stub', None),
    (' eslint-disable-line x -- ok // @ts-ignore', '@ts-ignore'),
])
def test_stacked_suppressions_are_judged_one_by_one(body, missing):
    assert commentrules._missing_reason(body) == missing


# --- round-2 review regressions ----------------------------------------------------


def test_a_block_scalar_that_is_the_sequence_entry():
    lexed = lexers.hashed('command:\n  - /bin/sh\n  - |\n    # not a comment\n    echo hi\n'
                          '  # after\n- >-\n  # x\n', 'yaml')
    assert comments(lexed) == [(6, 6, 'after', False, False)]


def test_a_comment_inside_a_command_substitution_hides_its_quotes():
    lexed = lexers.hashed('x="$(\n  # don\'t\n  echo hi\n)"\n# real\n', 'sh')
    assert comments(lexed) == [(5, 5, 'real', False, False)]


def test_docstring_columns_survive_a_form_feed_and_line_separator():
    lexed = lexers.python('x = 1\n\x0c\ns = "a\u2028b"\ndef f():\n    """Doc."""\n')
    assert lexed.code_lines == {1, 3, 4}


def test_a_long_blank_run_in_yaml_is_linear():
    import time
    start = time.monotonic()
    lexers.hashed('a: b\n' + ' ' * 40_000 + 'x\n', 'yaml')
    assert time.monotonic() - start < 1


# --- round-3 review regressions ----------------------------------------------------


def test_python_too_deep_for_ast_is_lexed_without_docstrings():
    source = 'x = ' + 'not ' * 20000 + '1  # tail\n'
    lexed = lexers.python(source)
    assert comments(lexed) == [(1, 1, 'tail', True, False)]
    assert findings_for('a.py', source, None, Config({'rules': {'docstring': {
        'severity': 'warn'}}})) == []
    previous = 'def f():\n    """Doc."""\n'
    assert findings_for('a.py', previous, source, Config({'rules': {'docstring': {
        'severity': 'warn'}}})) != []


def test_many_docstrings_and_a_long_header_are_linear():
    import time
    start = time.monotonic()
    lexers.python('def f():\n    "d"\n' * 8000)
    share({'a.sh': '# license\n' * 20000 + 'x=1\n'})
    assert time.monotonic() - start < 5


def test_a_parenthesised_docstring_is_a_comment():
    lexed = lexers.python('def f():\n    (\n        "a"  # note\n        "b"\n    )\n'
                          '    return 1\n')
    assert lexed.code_lines == {1, 2, 5, 6}
    assert (3, 3, 'note', False, False) in comments(lexed)
