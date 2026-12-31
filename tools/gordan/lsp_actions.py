"""Quick fixes for unresolved short names in the current compilation unit."""

from bisect import bisect_left, bisect_right
from pathlib import Path

from .lsp_features import project_index
from .lsp_index import BUILTINS, KEYWORDS, Index
from .lsp_project import Documents
from .lsp_references import token_range
from .lsp_syntax import Module, Symbol, parse


def selected_name(module: Module, start: int, end: int) -> int | None:
    if start == end:
        return module.name_at(start)
    first = max(0, bisect_right(module.starts, start) - 1)
    stop = bisect_left(module.starts, end)
    names = (i for i in range(first, stop) if module.end(i) > start and module.is_name(i))
    found = next(names, None)
    return found if next(names, None) is None else None


def candidates(index: Index, module: Module, i: int) -> list[Symbol]:
    suffix = "::" + module.word(i)
    symbols = [s for name, s in index.globals.items() if name.endswith(suffix) and name not in index.ambiguous]
    if not symbols:
        return []
    if i in module.type_uses:
        ref = module.type_uses[i]
        if not ref or any(s.external and s.start <= module.start(i) < s.end for s in module.globals.values()):
            return []
        return [s for s in symbols if s.kind in ("struct", "enum") and len(s.type_params) == len(ref.args)]
    if i in module.patterns:
        body = module.patterns[i]
        matched = index.match_type(module, body)
        used = {index.resolve(module, j) for j, other in module.patterns.items() if other == body}
        count = next((n for pattern, n in module.match_arms.values() if pattern == i), None)
        return [s for s in symbols if s.kind == "variant" and s not in used
                and len(s.parameters) == count and (not matched or s.type_ref.name == matched.name)]
    if i in module.call_args or module.word(i + 1) == "(":
        opening = module.type_end(i) + 1
        arguments = index.argument_types(module, opening, 0)
        matches = []
        for symbol in symbols:
            if symbol.kind not in ("fn", "struct", "variant") or len(symbol.parameters) != len(arguments):
                continue
            types = index.call_type_args(module, i, symbol)
            if types is None:
                continue
            # Index.call_bindings caches one callee per site. Each alternative needs its own bindings.
            bindings = dict(zip(symbol.type_params, types))
            if all(not actual or formal.match(actual, bindings)
                   for (_, formal), actual in zip(symbol.parameters, arguments)):
                matches.append(symbol)
        return matches
    return [s for s in symbols if s.kind == "var" or s.kind == "const" and module.word(i + 1) != "="]


def import_edit(module: Module, target: str) -> dict:
    doc = module.doc
    newline = "\r\n" if "\r\n" in doc.text else "\n"
    text = f"use {target};"
    first = module.start(module.import_end)
    line, _ = doc.line_column(first)
    if module.import_end:
        last = module.end(module.import_end - 1)
        previous, _ = doc.line_column(last)
        if previous == line:
            return {"range": doc.span(last, last), "newText": " " + text}
        # Keep a trailing comment with its original import.
        offset = doc.lines[previous + 1]
    else:
        # Leave header comments above the imports and documentation next to its declaration.
        while line and doc.line_text(line - 1).lstrip().startswith("///"):
            line -= 1
        offset = doc.lines[line]
        text += newline
    return {"range": doc.span(offset, offset), "newText": text + newline}


def code_actions(path: Path, opened: Documents, params: dict, versioned: bool) -> list:
    only = params["context"].get("only")
    if only and "quickfix" not in only and "" not in only:
        return []
    doc = opened[path]
    start, end = doc.offsets(params["range"])
    module = parse(doc)
    if not module.valid or module.broken_import:
        return []
    i = selected_name(module, start, end)
    if i is None or i < module.import_end or i in module.declarations or i in module.discards:
        return []
    name = module.word(i)
    if ("::" in name or name in KEYWORDS or name in BUILTINS or name in module.aliases
            or module.word(i - 1) == "." or module.word(i + 1) == ":"
            or module.local(name, module.start(i)) or module.type_param(name, module.start(i))):
        return []
    try:
        index = project_index(path, opened, "codeAction")
    except ValueError:
        return []
    if index.resolve(module, i) or len(index.aliases[module]) != len(module.aliases):
        return []

    def action(title, edit):
        if versioned:
            document = {"uri": doc.uri, "version": doc.version}
            workspace = {"documentChanges": [{"textDocument": document, "edits": [edit]}]}
        else:
            workspace = {"changes": {doc.uri: [edit]}}
        return {"title": title, "kind": "quickfix", "edit": workspace}

    targets = sorted(s.name for s in candidates(index, module, i))
    actions = []
    # Imports reserve the spelling throughout the file, even in unrelated scopes.
    if name not in module.locals and name not in module.type_params:
        imported = {s.name for s in index.aliases[module].values()}
        for target in targets:
            if target not in imported:
                actions.append(action(f"Import {target}", import_edit(module, target)))
    for target in targets:
        edit = {"range": token_range(doc, module.tokens[i]), "newText": target}
        actions.append(action(f"Replace with {target}", edit))
    return actions
