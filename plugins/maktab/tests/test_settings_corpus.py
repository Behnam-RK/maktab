"""The 3.1 settings against one fixture repo. With every default, `tahrir check` must print
what maktab 3.0.0 printed for it (fixtures/corpus.golden.json, made by that release)."""

from __future__ import annotations

import json
import shutil
import tomllib
from pathlib import Path

import pytest
from helpers import git

from docsteward.cli import main
from docsteward.config import Config, ConfigError

FIXTURES = Path(__file__).resolve().parent / 'fixtures'


@pytest.fixture(autouse=True)
def estimate(monkeypatch, tmp_path):
    monkeypatch.setenv('DOCS_COUNTER', 'estimate')
    monkeypatch.setenv('TIKTOKEN_CACHE_DIR', str(tmp_path / 'tiktoken'))


def check(root: Path, capsys, settings: str = '') -> dict:
    """`tahrir check --json` on a fresh copy of the corpus, `settings` appended to its config."""
    shutil.copytree(FIXTURES / 'corpus', root)
    if settings:
        with (root / '.docs.toml').open('a', encoding='utf-8') as config:
            config.write('\n' + settings)
    git(root, 'init', '-q', '-b', 'main')
    git(root, 'add', '-A')
    git(root, 'commit', '-qm', 'corpus')
    main(['check', '--json', '--root', str(root)])
    return json.loads(capsys.readouterr().out)


def rules_of(found: dict, rule: str) -> list[tuple[str, int]]:
    return [(f['rel'], f['line']) for f in found['findings'] if f['rule'] == rule]


def test_defaults_reproduce_the_3_0_output(tmp_path, capsys):
    golden = json.loads((FIXTURES / 'corpus.golden.json').read_text(encoding='utf-8'))
    assert check(tmp_path / 'repo', capsys) == golden


# --- [[totals]] ----------------------------------------------------------------


def test_totals_fail_over_max_with_the_estimate_grace(tmp_path, capsys):
    # README.md (61) + services/billing/README.md (6): 67 against round(40 * 1.35) = 54.
    found = check(tmp_path / 'repo', capsys, '[[totals]]\npath = "**/*.md"\nmax = 40\n')
    [total] = [f for f in found['findings'] if f['rule'] == 'doc-total']
    assert (total['rel'], total['severity']) == ('**/*.md', 'fail')
    assert total['message'] == '67 weighted tokens across its docs (max 54)'


def test_totals_pass_under_max_and_count_only_matching_docs(tmp_path, capsys):
    found = check(tmp_path / 'repo', capsys,
                  '[[totals]]\npath = "services/**"\nmax = 5\n'
                  '[[totals]]\npath = "**/*.md"\nmax = 60\n')
    assert rules_of(found, 'doc-total') == []


def test_totals_skip_exempt_docs(tmp_path, capsys):
    found = check(tmp_path / 'repo', capsys,
                  '[exclude]\nalways_exempt = ["README.md"]\n'
                  '[[totals]]\npath = "**/*.md"\nmax = 40\n')
    assert rules_of(found, 'doc-total') == []


@pytest.mark.parametrize('totals, message', [
    ('totals = 3', 'must be a list of tables'),
    ('[[totals]]\npath = "a"\n', 'each entry takes path, max'),
    ('[[totals]]\npath = "a"\nmax = 1.5\n', 'max must be a whole number'),
    ('[[totals]]\npath = "a"\nmax = -1\n', 'max must be a whole number'),
    ('[[totals]]\npath = 1\nmax = 1\n', 'path must be a string'),
])
def test_totals_are_validated(totals, message):
    with pytest.raises(ConfigError, match=message):
        Config(tomllib.loads(totals))


def test_totals_are_silent_when_the_rule_is_off(tmp_path, capsys):
    found = check(tmp_path / 'repo', capsys, '[[totals]]\npath = "**/*.md"\nmax = 1\n'
                  '[rules.doc-total]\nseverity = "off"\n')
    assert rules_of(found, 'doc-total') == []


# --- comment rules -------------------------------------------------------------

COMMENT_RULES_ON = ''.join(
    f'[rules.{rule}]\nseverity = "warn"\n'
    for rule in ('trailing-prose', 'suppression-needs-reason', 'banner')
)


def test_comment_rules_on_python_shell_terraform_and_yaml(tmp_path, capsys):
    found = check(tmp_path / 'repo', capsys, COMMENT_RULES_ON)
    assert rules_of(found, 'trailing-prose') == [
        ('infra/deploy.sh', 4), ('infra/main.tf', 2), ('infra/values.yaml', 3),
        ('services/billing/charge.py', 5), ('services/billing/charge.py', 13),
    ]
    assert rules_of(found, 'suppression-needs-reason') == [
        ('infra/deploy.sh', 5), ('services/billing/charge.py', 4),
        ('services/billing/charge.py', 14),
    ]
    assert rules_of(found, 'banner') == [
        ('infra/deploy.sh', 2), ('infra/main.tf', 1), ('infra/values.yaml', 2),
        ('services/billing/charge.py', 1), ('services/billing/charge.py', 3),
    ]


def test_comment_rules_are_off_by_default(tmp_path, capsys):
    found = check(tmp_path / 'repo', capsys)
    assert not {f['rule'] for f in found['findings']} & {
        'trailing-prose', 'suppression-needs-reason', 'banner'}


# --- TS / JS / Rust ------------------------------------------------------------

LANGUAGES_ON = '''
[typescript]
enabled = true
[rust]
enabled = true
runtime_surfaced_derives = ["JsonSchema", "Parser", "Args", "Subcommand"]
[exports]
paths = ["crates/**", "interfaces/**"]
[rules.doc-comment]
severity = "warn"
[rules.doc-comment-one-line]
severity = "warn"
'''


def test_tree_sitter_languages_on_the_corpus(tmp_path, capsys):
    found = check(tmp_path / 'repo', capsys, LANGUAGES_ON + COMMENT_RULES_ON)
    assert rules_of(found, 'doc-comment') == [
        ('crates/core/src/lib.rs', 12), ('interfaces/apps/admin/src/app.ts', 11)]
    assert rules_of(found, 'doc-comment-one-line') == [
        ('crates/core/src/lib.rs', 1), ('interfaces/apps/admin/src/app.ts', 1)]
    assert ('interfaces/apps/admin/src/app.ts', 16) in rules_of(found, 'comment-block')
    assert ('crates/core/src/lib.rs', 17) in rules_of(found, 'suppression-needs-reason')
    assert ('interfaces/apps/admin/src/util.js', 1) in rules_of(found, 'banner')


# --- [[comment_share]] ---------------------------------------------------------


def test_comment_share_fails_a_package_over_max(tmp_path, capsys):
    found = check(tmp_path / 'repo', capsys,
                  '[[comment_share]]\npackage = "services/billing"\nmax = 0.5\n'
                  '[[comment_share]]\npackage = "infra/"\nmax = 5\n')
    [share] = [f for f in found['findings'] if f['rule'] == 'comment-share']
    assert (share['rel'], share['severity']) == ('services/billing', 'fail')
    assert share['message'] == '11 comment lines per 9 code lines (1.22, max 0.5)'


def test_comment_share_counts_ts_and_rust_only_when_they_are_on(tmp_path, capsys):
    share = '[[comment_share]]\npackage = "crates"\nmax = 0.1\n'
    assert rules_of(check(tmp_path / 'off', capsys, share), 'comment-share') == []
    assert rules_of(check(tmp_path / 'on', capsys, share + LANGUAGES_ON), 'comment-share') == [
        ('crates', 1)]


@pytest.mark.parametrize('share, message', [
    ('[[comment_share]]\npackage = "a"\nmax = "x"\n', 'max must be a number'),
    ('[[comment_share]]\npackage = "a"\nmax = true\n', 'max must be a number'),
    ('[[comment_share]]\npackage = "a"\n', 'each entry takes package, max'),
])
def test_comment_share_is_validated(share, message):
    with pytest.raises(ConfigError, match=message):
        Config(tomllib.loads(share))


# --- markdown weights, mermaid-long, images ------------------------------------


def doc_tokens(found: dict) -> dict[str, int]:
    return {d['rel']: d['tokens'] for d in found['docs']}


def test_markdown_weights_reprice_mermaid_box_drawing_and_wide_cells(tmp_path, capsys):
    base = doc_tokens(check(tmp_path / 'base', capsys))['README.md']
    cheaper = doc_tokens(check(tmp_path / 'mermaid', capsys,
                               '[markdown]\nmermaid_weight = 0\n'))['README.md']
    boxed = doc_tokens(check(tmp_path / 'boxed', capsys,
                             '[markdown]\nbox_drawing_weight = 1\n'))['README.md']
    cells = doc_tokens(check(tmp_path / 'cells', capsys,
                             '[markdown]\ntable_cell_prose_words = 10\n'))['README.md']
    assert cheaper < base < boxed
    assert cells > base
    # The same values as today's weights change nothing.
    same = check(tmp_path / 'same', capsys,
                 '[markdown]\nmermaid_weight = 0.4\nbox_drawing_weight = 0.4\n')
    assert doc_tokens(same)['README.md'] == base


def test_mermaid_long(tmp_path, capsys):
    on = '[rules.mermaid-long]\nseverity = "warn"\n'
    assert rules_of(check(tmp_path / 'a', capsys, on), 'mermaid-long') == []
    assert rules_of(check(tmp_path / 'b', capsys, on + 'max_lines = 2\n'), 'mermaid-long') == [
        ('README.md', 5)]


def test_image_checks(tmp_path, capsys):
    found = check(tmp_path / 'repo', capsys, '[rules.image]\nseverity = "warn"\n')
    assert [(f['line'], f['message']) for f in found['findings'] if f['rule'] == 'image'] == [
        (22, 'image docs/img/missing.png has no alt text'),
        (22, 'image docs/img/missing.png — no such file'),
    ]


@pytest.mark.parametrize('table, message', [
    ('[markdown]\nmermaid_weight = "x"\n', 'mermaid_weight must be a number'),
    ('[markdown]\nbox_drawing_weight = -1\n', 'must not be negative'),
    ('[markdown]\ntable_cell_prose_words = 1.5\n', 'must be a whole number'),
])
def test_markdown_table_is_validated(table, message):
    with pytest.raises(ConfigError, match=message):
        Config(tomllib.loads(table))
