from __future__ import annotations

import importlib
from collections.abc import Iterator
from functools import cache
from pathlib import PurePosixPath
from typing import Any, NamedTuple

from ..config import Config, Rule, glob_match
from ..findings import Finding
from ..markdown import split_lines
from .blocks import comment_block_findings
from .lexers import Comment, Lexed


# Suffix to grammar, and the config table that turns the language on.
GRAMMARS = {
    '.ts': 'typescript', '.mts': 'typescript', '.cts': 'typescript', '.tsx': 'tsx',
    '.js': 'javascript', '.jsx': 'javascript', '.mjs': 'javascript', '.cjs': 'javascript',
    '.rs': 'rust',
}
TABLE = {'typescript': 'typescript', 'tsx': 'typescript', 'javascript': 'typescript',
         'rust': 'rust'}
LOADERS = {
    'typescript': ('tree_sitter_typescript', 'language_typescript'),
    'tsx': ('tree_sitter_typescript', 'language_tsx'),
    'javascript': ('tree_sitter_javascript', 'language'),
    'rust': ('tree_sitter_rust', 'language'),
}
COMMENTS = {'comment', 'line_comment', 'block_comment'}
EXTRA = 'tahrir[treesitter]'


def missing() -> str | None:
    """Why the extra can't be used, or None."""
    for module in ('tree_sitter', *(m for m, _ in LOADERS.values())):
        try:
            importlib.import_module(module)
        except ImportError as exc:
            return f'{module} is not installed ({exc}); install {EXTRA}'
    return None


def grammar_for(rel: str, config: Config) -> str | None:
    """The grammar to parse `rel` with, if its language is turned on."""
    grammar = GRAMMARS.get(PurePosixPath(rel).suffix)
    if grammar is None:
        return None
    enabled = config.typescript_enabled if TABLE[grammar] == 'typescript' else config.rust_enabled
    return grammar if enabled else None


@cache
def _parser(grammar: str) -> Any:
    import tree_sitter
    module, function = LOADERS[grammar]
    language = tree_sitter.Language(getattr(importlib.import_module(module), function)())
    return tree_sitter.Parser(language)


class Parsed(NamedTuple):
    lexed: Lexed
    nodes: list[Any]  # the comment nodes, in source order
    root: Any
    lines: list[str]


def _text(node: Any) -> str:
    return node.text.decode('utf-8', 'replace')


def _rows(node: Any) -> tuple[int, int]:
    end = node.end_point.row
    # A Rust line comment owns its newline, so it ends at column 0 of the next row.
    if node.end_point.column == 0 and end > node.start_point.row:
        end -= 1
    return node.start_point.row + 1, end + 1


def _is_doc(node: Any) -> bool:
    if node.type == 'comment':
        text = _text(node)
        return text.startswith('/**') and text != '/**/'
    return any(c.type in ('outer_doc_comment_marker', 'inner_doc_comment_marker')
               for c in node.children)


def _body(node: Any) -> str:
    text = _text(node).rstrip('\n')
    if text.startswith('/*'):
        return text[2:-2].lstrip('*!')
    return text[2:].lstrip('/!')


def parse(source: str, grammar: str) -> Parsed:
    root = _parser(grammar).parse(source.encode('utf-8')).root_node
    lines = split_lines(source)
    nodes: list[Any] = []
    code: set[int] = set()
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type in COMMENTS:
            nodes.append(node)
        elif node.child_count == 0:
            start, end = _rows(node)
            code.update(range(start, end + 1))
        else:
            stack.extend(reversed(node.children))
    nodes.sort(key=lambda n: n.start_byte)
    comments = []
    for node in nodes:
        start, end = _rows(node)
        row, column = node.start_point
        before = (lines[row][:column] if row < len(lines) else '').rstrip()
        if node.parent is not None and node.parent.type == 'jsx_expression':
            before = before.removesuffix('{')  # `{/* note */}` is JSX's own-line comment
        comments.append(Comment(start, end, _body(node), bool(before.strip()), _is_doc(node)))
    return Parsed(Lexed(comments, frozenset(code)), nodes, root, lines)


# --- comment blocks ------------------------------------------------------------


def _block_runs(parsed: Parsed, cap: int) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start = length = previous = 0
    for node, comment in zip(parsed.nodes, parsed.lexed.comments):
        if comment.trailing or comment.doc:
            continue
        if comment.end > comment.line:
            # A /* */ block is a block of its own.
            if comment.end - comment.line + 1 > cap:
                runs.append((comment.line, comment.end - comment.line + 1))
            continue
        if length and comment.line == previous + 1:
            length += 1
        else:
            if length > cap:
                runs.append((start, length))
            start, length = comment.line, 1
        previous = comment.line
    if length > cap:
        runs.append((start, length))
    return sorted(runs)


# --- doc comments --------------------------------------------------------------


def _target(node: Any) -> Any:
    sibling = node.next_named_sibling
    while sibling is not None and (sibling.type in COMMENTS or sibling.type == 'attribute_item'):
        sibling = sibling.next_named_sibling
    return sibling


def _ancestor(node: Any, types: tuple[str, ...]) -> Any:
    while node is not None and node.type not in types:
        node = node.parent
    return node


# What a member passes through on its way up to the declaration that exports it; any
# other node (a function body, an object literal) means it is local.
JS_MEMBER_OF = {'class_body', 'class_declaration', 'abstract_class_declaration', 'class',
                'interface_body', 'interface_declaration', 'object_type', 'enum_body',
                'enum_declaration', 'type_alias_declaration', 'ambient_declaration',
                'variable_declarator', 'lexical_declaration', 'variable_declaration'}
JS_MODULES = ('internal_module', 'module')


def _js_export_names(root: Any) -> set[str]:
    """Names a file exports apart from `export <declaration>`: `export { a, b as c }`,
    `export default a`, `export = a`."""
    names: set[str] = set()
    for statement in root.named_children:
        if statement.type != 'export_statement':
            continue
        for child in statement.named_children:
            if child.type == 'identifier':
                names.add(_text(child))
            elif child.type == 'export_clause':
                names |= {_text(s.child_by_field_name('name')) for s in child.named_children
                          if s.type == 'export_specifier'}
    return names


def _js_exported(target: Any, names: set[str]) -> bool:
    if any(c.type in ('private_property_identifier',) for c in target.children):
        return False
    if any(c.type == 'accessibility_modifier' and _text(c) != 'public' for c in target.children):
        return False
    node = target
    while True:
        parent = node.parent
        if node.type == 'export_statement':
            module = parent.parent if parent.type == 'statement_block' else None
            if module is None or module.type not in JS_MODULES:
                return parent.type == 'program'
            node = module  # exported from a namespace: as exported as the namespace
            continue
        if parent.type == 'program':
            # A top-level `declare ...` is global: as visible as an export.
            return node.type == 'ambient_declaration' or _name(node) in names
        module = parent.parent if parent.type == 'statement_block' else None
        if module is not None and module.type in JS_MODULES and \
                module.parent.type == 'ambient_declaration':
            node = module  # a `declare namespace` exports every member
            continue
        if parent.type not in JS_MEMBER_OF and parent.type != 'export_statement':
            return False
        node = parent


def _pub(item: Any) -> bool:
    return any(c.type == 'visibility_modifier' and _text(c) == 'pub' for c in item.children)


def _rust_owner(node: Any, target: Any) -> Any:
    """The item whose visibility and derives decide: a field's or variant's type, an inner
    doc's module (None for the crate root)."""
    if _is_inner(node):
        return _ancestor(node.parent, ('mod_item',))
    if target is not None and target.type in ('field_declaration', 'enum_variant'):
        return _ancestor(target, ('struct_item', 'enum_item', 'union_item'))
    return target


def _is_inner(node: Any) -> bool:
    return any(c.type == 'inner_doc_comment_marker' for c in node.children)


def _rust_exported(node: Any, target: Any) -> bool:
    if _is_inner(node):
        owner = _rust_owner(node, target)
        return owner is None or _pub(owner)
    if target is None:
        return False
    # A trait's items, and a trait impl's, take no `pub`: they are as public as the trait.
    holder = target.parent.parent if target.parent.type == 'declaration_list' else None
    if holder is not None and holder.type == 'trait_item':
        return _pub(holder)
    if holder is not None and holder.type == 'impl_item' and holder.child_by_field_name('trait'):
        return True
    if target.type in ('field_declaration',):
        return _pub(target) and _pub(_rust_owner(node, target))
    return _pub(_rust_owner(node, target))


def _derives(item: Any) -> set[str]:
    names: set[str] = set()
    sibling = item.prev_named_sibling if item is not None else None
    while sibling is not None and (sibling.type in COMMENTS or sibling.type == 'attribute_item'):
        if sibling.type == 'attribute_item' and _attribute_path(sibling) == 'derive':
            names |= {_text(n).rsplit('::', 1)[-1] for n in _leaves(sibling)
                      if n.type in ('identifier', 'scoped_identifier')}
        sibling = sibling.prev_named_sibling
    return names


def _first_code(node: Any) -> Any:
    return next((c for c in node.named_children if c.type not in COMMENTS), None)


# `#[derive(...)]` → derive; '' when there is no path (`#[]`, comments only).
def _attribute_path(item: Any) -> str:
    attribute = _first_code(item)
    path = _first_code(attribute) if attribute is not None else None
    return _text(path) if path is not None else ''


# Every named descendant, in source order, lazily: a hostile file nests deep, and a
# caller after the first identifier stops there.
def _leaves(node: Any) -> Iterator[Any]:
    stack = list(reversed(node.named_children))
    while stack:
        child = stack.pop()
        yield child
        stack.extend(reversed(child.named_children))


def _runtime_read(grammar: str, node: Any, target: Any, config: Config) -> bool:
    if grammar == 'rust':
        owner = _rust_owner(node, target)
        return bool(_derives(owner) & set(config.rust_runtime_surfaced_derives))
    return any(tag in _text(node) for tag in config.typescript_runtime_surfaced_tags)


def _name(target: Any) -> str:
    if target is None:
        return 'nothing'
    declaration = target
    if target.type == 'export_statement' and target.named_children:
        declaration = target.named_children[0]
    name = declaration.child_by_field_name('name')
    if name is None and declaration.named_children:
        name = next((c for c in _leaves(declaration) if c.type.endswith('identifier')), None)
    return _text(name) if name is not None else declaration.type


# Rustdoc's `///` and `//!` are one node a line: consecutive lines of one kind are one doc
# comment, judged by its last node, which is the one beside the item.
def _doc_groups(parsed: Parsed) -> list[tuple[Any, Comment]]:
    groups: list[tuple[Any, Comment]] = []
    for node, comment in zip(parsed.nodes, parsed.lexed.comments):
        if not comment.doc:
            continue
        if groups and node.type == 'line_comment' and not comment.trailing:
            last, merged = groups[-1]
            if (last.type == 'line_comment' and merged.end + 1 == comment.line
                    and _is_inner(last) == _is_inner(node)):
                groups[-1] = (node, merged._replace(end=comment.line,
                                                    body=f'{merged.body}\n{comment.body}'))
                continue
        groups.append((node, comment))
    return groups


def doc_findings(rel: str, grammar: str, parsed: Parsed, config: Config) -> list[Finding]:
    rule = config.rule('doc-comment', rel)
    one_line = config.rule('doc-comment-one-line', rel)
    if not rule.on and not one_line.on:
        return []
    exports_here = any(glob_match(rel, pattern) for pattern in config.export_paths)
    names = _js_export_names(parsed.root) if grammar != 'rust' else set()
    out: list[Finding] = []
    for node, comment in _doc_groups(parsed):
        target = _target(node)
        label = 'its module' if _is_inner(node) else _name(target)
        if _runtime_read(grammar, node, target, config):
            continue
        exported = _rust_exported(node, target) if grammar == 'rust' else (
            target is not None and _js_exported(target, names))
        if exported and exports_here:
            lines = [ln for ln in comment.body.splitlines() if ln.strip().strip('*').strip()]
            if one_line.on and len(lines) > 1:
                out.append(Finding(rel, comment.line, one_line.id, one_line.severity,
                                   f'doc comment on {label} runs {len(lines)} lines '
                                   '— an export gets one'))
            continue
        if rule.on:
            out.append(Finding(rel, comment.line, rule.id, rule.severity,
                               f'doc comment on {label} — not read at runtime, and '
                               'not an export under [exports] paths'))
    return out


# --- Rust #[allow] -------------------------------------------------------------


def allow_findings(rel: str, parsed: Parsed, rule: Rule) -> list[Finding]:
    out: list[Finding] = []
    stack = [parsed.root]
    while stack:
        node = stack.pop()
        stack.extend(node.named_children)
        if node.type not in ('attribute_item', 'inner_attribute_item'):
            continue
        path = _attribute_path(node)
        if path not in ('allow', 'expect'):
            continue
        reasoned = any(n.type == 'identifier' and _text(n) == 'reason' for n in _leaves(node))
        row = node.end_point.row
        commented = any(c.start_point.row == row and c.start_byte >= node.end_byte
                        for c in parsed.nodes)
        if not reasoned and not commented:
            out.append(Finding(rel, node.start_point.row + 1, rule.id, rule.severity,
                               f'`#[{path}(...)]` has no reason — add reason = "..."'))
    return sorted(out, key=lambda f: f.line)


def findings_for(rel: str, grammar: str, parsed: Parsed, config: Config) -> list[Finding]:
    out: list[Finding] = []
    block = config.rule('comment-block', rel)
    if block.on and config.comments_enabled:
        out += comment_block_findings(rel, block, _block_runs(parsed, block.opts['max_lines']))
    out += doc_findings(rel, grammar, parsed, config)
    suppression = config.rule('suppression-needs-reason', rel)
    if grammar == 'rust' and suppression.on:
        out += allow_findings(rel, parsed, suppression)
    return out
