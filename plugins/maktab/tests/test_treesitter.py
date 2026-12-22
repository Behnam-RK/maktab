from __future__ import annotations

import sys
import tomllib

import pytest

from docsteward.analyzers import findings_for, lex, treesitter
from docsteward.cli import main
from docsteward.config import Config

ON = '''
[typescript]
enabled = true
runtime_surfaced_tags = ["@openapi"]
[rust]
enabled = true
runtime_surfaced_derives = ["JsonSchema", "Parser"]
[exports]
paths = ["pub/**"]
[rules.doc-comment]
severity = "warn"
[rules.doc-comment-one-line]
severity = "warn"
[rules.suppression-needs-reason]
severity = "warn"
'''


def config(extra: str = '') -> Config:
    return Config(tomllib.loads(ON + extra))


def found(rel: str, source: str, settings: Config | None = None) -> list[tuple[int, str]]:
    return [(f.line, f.rule) for f in findings_for(rel, source, None, settings or config())]


# --- which files ---------------------------------------------------------------


def test_languages_are_off_until_turned_on():
    assert treesitter.grammar_for('a.ts', Config()) is None
    assert treesitter.grammar_for('a.rs', config()) == 'rust'
    assert treesitter.grammar_for('a.tsx', config()) == 'tsx'
    assert treesitter.grammar_for('a.mjs', config()) == 'javascript'
    assert treesitter.grammar_for('a.py', config()) is None


def test_off_ts_keeps_todays_prefix_analysis():
    source = '// a\n// b\n// c\n// d\nlet x = 1;\n'
    assert [f.rule for f in findings_for('a.ts', source, None, Config())] == ['comment-block']


def test_lex_uses_the_grammar_when_on():
    lexed = lex('a.ts', 'let x = 1; // c\n', config())
    assert [(c.line, c.trailing) for c in lexed.comments] == [(1, True)]


# --- comment blocks ------------------------------------------------------------


def test_block_comments_count_as_blocks_and_doc_comments_do_not():
    source = ('/* one\n two\n three\n four */\nlet a = 1;\n'
              '// a\n// b\n// c\n// d\n'
              '/**\n * doc\n * doc\n * doc\n */\nexport const b = 2;\n'
              '/* short */\n')
    assert [(line, rule) for line, rule in found('a.ts', source) if rule == 'comment-block'] == [
        (1, 'comment-block'), (6, 'comment-block')]


def test_comment_block_honours_the_kill_switch():
    source = '// a\n// b\n// c\n// d\nlet x = 1;\n'
    assert found('a.ts', source, config('[comments]\nenabled = false\n')) == []


# --- doc comments: TS / JS -----------------------------------------------------


def test_js_doc_comment_rules():
    source = '''/** Exported. */
export function a() {}
/** Not exported. */
function b() {}
/**
 * Two
 * lines.
 */
export class C {
  /** Public member. */
  m() {}
  /** Private member. */
  private p() {}
  /** Hash-private. */
  #q() {}
}
/** @openapi read by the server */
function d() {}
/** Nothing follows. */
'''
    assert found('pub/a.ts', source) == [
        (3, 'doc-comment'), (5, 'doc-comment-one-line'), (12, 'doc-comment'),
        (14, 'doc-comment'), (19, 'doc-comment')]
    # Outside [exports] paths even an export's doc comment goes.
    assert [line for line, _ in found('lib/a.ts', source)] == [1, 3, 5, 10, 12, 14, 19]


def test_doc_comment_names_what_it_documents():
    [finding] = findings_for('a.js', '/** x */\nconst value = 1;\n', None, config())
    assert finding.message.startswith('doc comment on value —')
    [finding] = findings_for('a.js', '/** x */\n', None, config())
    assert finding.message.startswith('doc comment on nothing —')


# --- doc comments: Rust --------------------------------------------------------


RUST = '''//! Crate doc.
//! Second line.

/// Exported.
pub fn a() {}
/// Crate-private.
pub(crate) fn b() {}
/// Read by schemars.
#[derive(Debug, schemars::JsonSchema)]
struct S {
    /// Field, read too.
    id: u32,
}
pub struct P {
    /// Pub field of a pub struct.
    pub x: u8,
    /// Private field.
    y: u8,
}
pub enum E {
    /// Variant of a pub enum.
    V,
}
mod inner {
    //! Inner doc of a private module.
}
pub mod outer {
    //! Inner doc of a pub module.
}
#[allow(dead_code)]
fn c() {}
#[allow(dead_code, reason = "kept for the tests")]
fn d() {}
#[expect(unused)] // the macro needs it
fn e() {}
#![allow(clippy::all)]
#[derive(Debug)]
fn f() {}
'''


def test_rust_doc_comment_rules():
    assert found('pub/lib.rs', RUST) == [
        (1, 'doc-comment-one-line'), (6, 'doc-comment'), (17, 'doc-comment'),
        (25, 'doc-comment'), (30, 'suppression-needs-reason'),
        (36, 'suppression-needs-reason'),
    ]


def test_inner_doc_comments_are_labelled_by_their_module():
    messages = [f.message for f in findings_for('lib.rs', '//! Crate.\n', None, config())]
    assert messages == ['doc comment on its module — not read at runtime, and not an export '
                        'under [exports] paths']


def test_nothing_reported_when_the_doc_rules_are_off():
    off = Config(tomllib.loads('[rust]\nenabled = true\n'))
    assert findings_for('lib.rs', RUST, None, off) == []


# --- Python [exports] ----------------------------------------------------------


def test_python_exports_keep_a_one_line_docstring():
    source = ('"""Module."""\n\n\ndef api():\n    """One.\n\n    Two.\n    """\n\n\n'
              'def _private():\n    """Private."""\n\n\nclass K:\n    def _m(self):\n'
              '        """Hidden."""\n')
    settings = Config(tomllib.loads(ON + '[rules.docstring]\nseverity = "fail"\n'))
    assert found('pub/m.py', source, settings) == [
        (4, 'doc-comment-one-line'), (11, 'docstring'), (16, 'docstring')]
    assert [rule for _, rule in found('lib/m.py', source, settings)] == ['docstring'] * 4


def test_python_one_line_rule_alone_still_parses():
    settings = Config(tomllib.loads(
        '[exports]\npaths = ["**"]\n[rules.doc-comment-one-line]\nseverity = "warn"\n'))
    assert found('m.py', 'def f():\n    """A.\n\n    B."""\n\n\ndef _g():\n    """C."""\n',
                 settings) == [(1, 'doc-comment-one-line')]


# --- the extra -----------------------------------------------------------------


def test_missing_names_what_is_not_installed(monkeypatch):
    assert treesitter.missing() is None
    monkeypatch.setitem(sys.modules, 'tree_sitter_rust', None)
    assert 'tree_sitter_rust is not installed' in treesitter.missing()
    assert 'tahrir[treesitter]' in treesitter.missing()


def test_check_refuses_a_language_turned_on_without_the_extra(tmp_path, monkeypatch, capsys):
    (tmp_path / '.docs.toml').write_text('[rust]\nenabled = true\n', encoding='utf-8')
    monkeypatch.setitem(sys.modules, 'tree_sitter', None)
    assert main(['check', '--root', str(tmp_path)]) == 2
    assert '[typescript]/[rust] enabled, but tree_sitter is not installed' in \
        capsys.readouterr().err


@pytest.mark.parametrize('table', ['[typescript]\nenabled = 1\n', '[rust]\nderives = []\n',
                                   '[exports]\npaths = "a"\n'])
def test_language_tables_are_validated(table):
    from docsteward.config import ConfigError
    with pytest.raises(ConfigError):
        Config(tomllib.loads(table))


def test_short_blocks_and_a_run_at_end_of_file():
    source = '/* two\n lines */\nlet a = 1;\n// a\n// b\n// c\n// d\n'
    assert found('a.ts', source) == [(4, 'comment-block')]


def test_a_rust_doc_comment_with_nothing_after_it():
    assert found('pub/lib.rs', 'pub fn a() {}\n/// Dangling.\n#[]\n') == [(2, 'doc-comment')]


def test_one_line_rule_alone_skips_what_is_not_an_export():
    settings = Config(tomllib.loads(
        '[typescript]\nenabled = true\n[exports]\npaths = ["**"]\n'
        '[rules.doc-comment-one-line]\nseverity = "warn"\n'))
    source = '/** A.\n * B. */\nfunction a() {}\n/** C.\n * D. */\nexport function b() {}\n'
    assert found('a.ts', source, settings) == [(4, 'doc-comment-one-line')]
