"""The 3.1 settings against one fixture repo. With every default, `tahrir check` must print
what maktab 3.0.0 printed for it (fixtures/corpus.golden.json, made by that release)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from helpers import git

from docsteward.cli import main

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
