"""Find references and plan safe edits across each caller's dependency graph."""

import re
from collections.abc import Iterator
from pathlib import Path

from .lex import IDENTIFIER, QUALIFIED, Token
from .lsp_document import Document, file_path
from .lsp_index import BUILTINS, KEYWORDS, Index
from .lsp_project import Documents, caller_paths, read_document, source_area, vendored
from .lsp_syntax import Module, Symbol, parse


def token_range(doc: Document, token: Token) -> dict:
    return doc.span(token.start, token.end)


def location(doc: Document, token: Token) -> dict:
    return {"uri": doc.uri, "range": token_range(doc, token)}


def reference_indexes(index: Index, origin: Module | None, opened: Documents, folders: set[Path], *,
                      strict: bool) -> Iterator[tuple[Path | None, Index]]:
    yield source_area(file_path(index.modules[0].doc.uri)), index
    if origin is None:
        return
    # Keep declaration identity stable across indexes even if the parse cache evicts a module.
    modules = {file_path(m.doc.uri): m for m in index.modules}
    initial = set(modules)
    declaration = file_path(origin.doc.uri)
    for area, files in caller_paths(declaration, folders, opened, strict=strict):
        if files == initial:
            continue
        try:
            for path in sorted(files - modules.keys()):
                modules[path] = parse(read_document(path, opened))
        except (OSError, ValueError):
            if strict:
                raise
            continue
        yield area, Index([modules[path] for path in sorted(files)])


def prepare_rename(index: Index, symbol: Symbol, i: int) -> dict | None:
    module = index.modules[0]
    token = module.tokens[i]
    origin = symbol.module if token.text == symbol.name else module
    if (symbol.external or index.ambiguous_declaration(symbol)
            or vendored(source_area(file_path(origin.doc.uri)))):
        return None
    return {"range": token_range(module.doc, token), "placeholder": token.text}


def validate_name(name: str, *, qualified: bool):
    if (not isinstance(name, str) or not re.fullmatch(QUALIFIED if qualified else IDENTIFIER, name)
            or name in KEYWORDS or name in BUILTINS):
        raise ValueError("Expected a non-reserved Gordon identifier" if qualified
                         else "Expected an unqualified, non-reserved Gordon identifier")


def validate_module(index: Index, module: Module):
    if not module.valid:
        raise ValueError("Fix unmatched delimiters and invalid tokens before renaming")
    if module.broken_import:
        raise ValueError(f"Fix incomplete or misplaced use declarations in {module.doc.uri} before renaming")
    for name in module.aliases:
        if name not in index.aliases[module]:
            raise ValueError(f"Unresolved or conflicting import {name} in {module.doc.uri}")


def rename_alias(index: Index, alias: str, name: str, opened: Documents, folders: set[Path]) -> dict:
    module = index.modules[0]
    doc = module.doc
    area = source_area(file_path(doc.uri))
    if vendored(area):
        raise ValueError(f"Cannot rename inside a vendored dependency: {area}")
    validate_name(name, qualified=False)
    if name != alias and (name in module.aliases or name in module.locals or name in module.type_params):
        raise ValueError(f"Rename would conflict with {name} in {doc.uri}")
    # A caller or suite may introduce a top-level name into this file's compilation unit.
    for _, caller in reference_indexes(index, module, opened, folders, strict=True):
        validate_module(caller, module)
        if name in caller.globals:
            raise ValueError(f"Global {name} already exists")
    item = module.aliases[alias]
    target = index.aliases[module][alias]
    edits = []
    if item.alias is None and name != alias:
        end = module.end(item.target)
        edits.append({"range": doc.span(end, end), "newText": f" as {name}"})
    for i, token in enumerate(module.tokens):
        if token.text == alias and index.resolve(module, i) is target:
            edits.append({"range": token_range(doc, token), "newText": name})
    return {"changes": {doc.uri: edits}}


def validate_rename(index: Index, symbol: Symbol, name: str):
    if symbol.external:
        raise ValueError(f"Cannot rename external C function {symbol.name} from Gordon")
    if name == "_" and symbol in symbol.module.bindings:
        raise ValueError("A pattern binding renamed to _ would discard its payload")
    validate_name(name, qualified=not (symbol.scope or symbol.owner))
    modules = [symbol.module] if symbol.scope else index.modules
    for module in modules:
        validate_module(index, module)
    if index.ambiguous_declaration(symbol):
        raise ValueError(f"Ambiguous declaration of {symbol.name}")
    if name == symbol.name:
        return
    if symbol.owner:
        if name in symbol.module.members[symbol.owner]:
            raise ValueError(f"Field {name} already exists")
        for module in modules:
            for i, token in enumerate(module.tokens):
                if token.text == symbol.name and module.word(i - 1) == "." and not index.resolve(module, i):
                    raise ValueError(f"Cannot resolve all uses of field {symbol.name}")
        return
    if name in index.globals:
        raise ValueError(f"Global {name} already exists")
    for module in modules:
        if name in module.aliases:
            raise ValueError(f"Rename would conflict with import {name} in {module.doc.uri}")
        for other in (*module.locals.get(name, ()), *module.type_params.get(name, ())):
            if not symbol.scope or other.visible(symbol.scope[0]) or symbol.visible(other.scope[0]):
                raise ValueError(f"Rename would conflict with {name}")


def replacement(module: Module, i: int, name: str) -> str:
    item = module.imports.get(i)
    if item:
        if "::" not in name:
            raise ValueError("Choose a qualified name for a declaration imported with use")
        alias = item.name(module.tokens)
        if item.alias is None and name.rsplit("::", 1)[-1] != alias:
            return f"{name} as {alias}"
    return name


def references(index: Index, symbol: Symbol, i: int, opened: Documents, folders: set[Path],
               params: dict, *, rename: bool):
    include = rename or params.get("context", {}).get("includeDeclaration", True)
    if not rename and index.ambiguous_declaration(symbol):
        return []
    areas = {}
    matches = {}
    caller_matches = set()
    try:
        spelling = index.modules[0].word(i)
        if rename and spelling != symbol.name:
            return rename_alias(index, spelling, params["newName"], opened, folders)
        origin = None if symbol.scope else symbol.module
        for area, caller in reference_indexes(index, origin, opened, folders, strict=rename):
            if rename:
                validate_rename(caller, symbol, params["newName"])
            elif caller.ambiguous_declaration(symbol):
                continue
            for module, j in caller.references(symbol, include):
                doc, token = module.doc, module.tokens[j]
                if rename and token.text != symbol.name:
                    continue
                if doc.uri not in areas:
                    areas[doc.uri] = source_area(file_path(doc.uri))
                if areas[doc.uri] == area:
                    matches[doc.uri, token.start] = module, j
                elif rename:
                    caller_matches.add((doc.uri, token.start))
        ordered = (matches[key] for key in sorted(matches))
        if not rename:
            return [location(m.doc, m.tokens[j]) for m, j in ordered]
        # A shared source may bind to different definitions supplied by two applications.
        # Only edit uses confirmed by the source's own dependency graph.
        if not caller_matches.issubset(matches):
            raise ValueError(f"Cannot resolve {symbol.name} independently of its callers")
        changes = {}
        for module, j in ordered:
            doc = module.doc
            if doc.uri not in changes and vendored(areas[doc.uri]):
                raise ValueError(f"Cannot rename inside a vendored dependency: {areas[doc.uri]}")
            edit = {"range": token_range(doc, module.tokens[j]), "newText": replacement(module, j, params["newName"])}
            changes.setdefault(doc.uri, []).append(edit)
        return {"changes": changes}
    except OSError as exc:
        raise ValueError(f"Cannot load package: {exc}") from exc
