"""Translate Gordan symbols and source changes into LSP results."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

from .fmt import format_source
from .lex import EXTERN_PARAMS, EXTERN_RESULTS, Token
from .lsp_calls import INTEGER_INTRINSICS, integer_operand
from .lsp_document import file_path
from .lsp_index import ARRAYS, BUILTINS, KEYWORDS, PRIMITIVES, Index
from .lsp_project import Documents, read_document, source_area, source_paths, workspace_paths
from .lsp_references import location, prepare_rename, reference_indexes, references, token_range, validate_module
from .lsp_syntax import QUANTIFIERS, Module, Symbol, Type, fold_signature, parse

# SymbolKind and CompletionItemKind use different values on the wire.
SYMBOL_KINDS = {"fn": 12, "struct": 23, "field": 8, "var": 13, "const": 14, "enum": 10, "variant": 22}
COMPLETION_KINDS = {"fn": 3, "struct": 22, "field": 5, "const": 21, "enum": 13, "variant": 20,
                    "type_param": 25}
SIGNATURES = BUILTINS | QUANTIFIERS
GHOST_ASSERT = "ghost assert" + BUILTINS["assert"].partition(" -> ")[0]
GHOST_CALLS = {"len", "old", "permutation", "u64", "i64", "to_f64", "to_i64", "f64_bits", "f64_from_bits", "sqrt",
               *INTEGER_INTRINSICS, *QUANTIFIERS}
SEMANTIC_LEGEND = {
    "tokenTypes": ["namespace", "type", "struct", "enum", "typeParameter", "function",
                   "enumMember", "property", "parameter", "variable", "keyword"],
    "tokenModifiers": ["declaration", "readonly", "defaultLibrary"],
}
TOKEN_TYPES = {name: i for i, name in enumerate(SEMANTIC_LEGEND["tokenTypes"])}
MODIFIERS = {name: 1 << i for i, name in enumerate(SEMANTIC_LEGEND["tokenModifiers"])}
SEMANTIC_KINDS = {
    "struct": "struct", "enum": "enum", "type_param": "typeParameter", "fn": "function",
    "variant": "enumMember", "field": "property", "param": "parameter",
    "const": "variable", "let": "variable", "var": "variable", "binding": "variable",
}
PRIMITIVE_NAMES = {t.name for t in PRIMITIVES} | {"void"}


def flat_symbols(module: Module, query: str = ""):
    for _, symbol in sorted(module.declarations.items()):
        if symbol.scope or symbol.kind not in SYMBOL_KINDS or query not in symbol.name.casefold():
            continue
        info = {"name": symbol.name, "kind": SYMBOL_KINDS[symbol.kind],
                "location": location(module.doc, symbol.token)}
        if symbol.kind == "field":
            info["containerName"] = symbol.owner
        elif symbol.kind == "variant":
            info["containerName"] = symbol.type_ref.name
        yield info


def workspace_symbols(query: str, folders: set[Path], opened: Documents) -> list:
    if not isinstance(query, str):
        raise ValueError("Expected a symbol query")
    query = query.casefold()
    result = []
    for path in sorted(workspace_paths(folders, opened)):
        try:
            module = parse(read_document(path, opened))
        except (OSError, ValueError):
            continue
        result.extend(flat_symbols(module, query))
    return result


def describe(symbol: Symbol) -> dict:
    doc = symbol.module.doc
    return {"name": symbol.name, "kind": SYMBOL_KINDS[symbol.kind], "detail": symbol.detail,
            "range": doc.span(symbol.start, symbol.end), "selectionRange": token_range(doc, symbol.token)}


def document_symbols(module: Module, hierarchical: bool) -> list:
    if not hierarchical:
        return list(flat_symbols(module))
    result = []
    for symbol in module.globals.values():
        if symbol.kind == "variant" or symbol.kind not in SYMBOL_KINDS:
            continue
        entry = describe(symbol)
        result.append(entry)
        if symbol.kind in ("struct", "enum"):
            entry["children"] = [describe(s) for s in module.members[symbol.name].values()]
    return result


def match_variants(index: Index, module: Module, i: int) -> tuple[Type | None, dict[str, Symbol]] | None:
    used = set()
    if module.word(i) != "let":
        if module.word(i) == ",":
            i -= 1
        if not module.matches or module.word(i) not in ("{", "}"):
            return None
        while i >= 0 and module.word(i) != "{":
            if module.word(i) in (")", "}", "]") and i in module.pairs:
                i = module.pairs[i]
            elif i in module.fallbacks:
                return None, {}
            elif i in module.patterns:
                used.add(index.resolve(module, i))
            i -= 1
    if i not in module.matches:
        return None
    matched = index.match_type(module, i)
    if not matched and module.word(i) == "let":
        # While typing a conditional the variant usually precedes its subject.
        visible = index.globals | index.aliases[module]
        return None, {k: v for k, v in visible.items() if v.kind == "variant"}
    enum = index.owner(matched)
    if not enum or enum.kind != "enum":
        return None, {}
    remaining = {k: v for k, v in enum.module.members[enum.name].items() if v not in used}
    remaining.update((name, symbol) for name, symbol in index.aliases[module].items()
                     if remaining.get(symbol.name) is symbol)
    return matched, remaining


def ghost_keywords(module: Module, head: int) -> list:
    if not any(s.kind == "fn" and not s.pure and not s.external and s.start <= module.start(head) < s.end
               for s in module.globals.values()):
        return []
    i = head - 1
    while i >= 0:
        word = module.word(i)
        if i in module.conditional_starts:
            i = module.conditional_starts[i]
        elif word in ("{", "}"):
            return [{"label": "let", "kind": 14}, {"label": "assert", "kind": 14, "detail": GHOST_ASSERT}]
        elif word in ("while", "for"):
            return [{"label": "invariant", "kind": 14}]
        elif word == "fn":
            return [{"label": name, "kind": 14} for name in ("requires", "ensures")]
        i -= 1
    return []


def builtin_signature(index: Index, module: Module, i: int) -> str:
    name = module.word(i)
    if name == "assert" and module.word(i - 1) == "ghost":
        return GHOST_ASSERT
    if intrinsic := INTEGER_INTRINSICS.get(name):
        return name + intrinsic.signature(integer_operand(index, module, i))
    if (quantifier := module.quantifiers.get(i + 1)) and quantifier.accumulator:
        return name + fold_signature(index.value_type(quantifier.accumulator))
    return name + SIGNATURES[name]


def completion(index: Index, module: Module, offset: int) -> list:
    if module.in_literal(offset):
        return []
    previous = bisect_left(module.starts, offset) - 1
    if previous >= 0:
        token = module.tokens[previous]
        if token.kind in ("number", "float", "invalid_number") and offset <= token.end:
            return []
    prefix = ""
    replace_end = offset
    if module.is_name(previous) and module.end(previous) >= offset:
        text = module.doc.text[module.start(previous):offset]
        head, sep, tail = text.rpartition("::")
        prefix = head + sep
        replace_end = module.end(previous)
        previous -= 1
    elif (module.is_name(previous - 2) and
          module.doc.text[module.end(previous - 2):offset] == "::"):
        prefix = module.word(previous - 2) + "::"
        tail = ""
        previous -= 3
    receiver = None
    if previous in module.import_keywords:
        if module.word(previous) != "use":
            return []
        symbols = {name: s for name, s in index.globals.items() if "::" in name and name not in index.ambiguous}
        items = {}
    elif previous - 1 in module.import_keywords and "::" in module.word(previous):
        return [{"label": "as", "kind": 14}]
    elif module.word(previous) == "ghost":
        return ghost_keywords(module, previous)
    elif module.word(previous) == ".":
        receiver = index.expression_type(module, previous - 1)
        symbols = index.type_fields(receiver)
        items = {}
    elif (variants := match_variants(index, module, previous)) is not None:
        receiver, symbols = variants
        items = {}
    elif index.type_position(module, previous):
        if any(s.external and s.start <= module.start(previous) < s.end for s in module.globals.values()):
            types = EXTERN_RESULTS if module.word(previous) == "->" else EXTERN_PARAMS
            return [{"label": name, "kind": 14} for name in types]
        visible = index.globals | index.aliases[module]
        symbols = {k: v for k, v in visible.items() if v.kind in ("struct", "enum")}
        for name in module.type_params:
            if param := module.type_param(name, offset):
                symbols[name] = param
        decl = module.declarations.get(previous - 1)
        ghost_type = module.word(previous) == ":" and decl and decl.ghost
        items = {t.name: {"label": t.name, "kind": 14} for t in PRIMITIVES if not ghost_type or t not in ARRAYS}
        if module.word(previous) == "->":
            items["void"] = {"label": "void", "kind": 14}
    else:
        symbols = index.globals | index.aliases[module]
        ghost = module.in_ghost(offset)
        if ghost:
            symbols = {k: v for k, v in symbols.items() if v.pure or v.kind in ("var", "const")}
        call = module.word(previous + 1) if module.word(previous + 2) == "(" else ""
        for name in module.locals:
            if name == call and name in BUILTINS:
                continue
            if local := module.local(name, offset):
                if local.ghost and not ghost:
                    symbols.pop(name, None)
                else:
                    symbols[name] = local
        words = ("true", "false", "if", "else", "match", "in") if ghost else KEYWORDS
        items = {word: {"label": word, "kind": 14} for word in words}
        if previous < module.import_end:
            items["use"] = {"label": "use", "kind": 14}
        operand = integer_operand(index, module, previous + 1)
        for name, signature in SIGNATURES.items():
            if ghost and name not in GHOST_CALLS:
                continue
            if operand and name in INTEGER_INTRINSICS:
                signature = INTEGER_INTRINSICS[name].signature(operand)
            detail = name + signature
            if name == "fold_left" and module.word(previous + 1) == name:
                detail = builtin_signature(index, module, previous + 1)
            items[name] = {"label": name, "kind": 14 if name in QUANTIFIERS else 3, "detail": detail}
    if prefix:
        replace = module.doc.span(offset - len(tail), replace_end)
        return [
            {"label": name[len(prefix):], "kind": COMPLETION_KINDS.get(symbol.kind, 6),
             "detail": index.detail(symbol, receiver),
             "textEdit": {"range": replace, "newText": name[len(prefix):]}}
            for name, symbol in symbols.items() if name.startswith(prefix)
        ]
    for name, symbol in symbols.items():
        items[name] = {"label": name, "kind": COMPLETION_KINDS.get(symbol.kind, 6),
                       "detail": index.detail(symbol, receiver)}
    return list(items.values())


def signature_help(index: Index, module: Module, offset: int) -> dict | None:
    if module.in_literal(offset):
        return None
    i = bisect_left(module.starts, offset) - 1
    argument = 0
    while i >= 0:
        word = module.word(i)
        if i in module.signature_heads:
            i = module.signature_heads[i]
        elif word in (";", "{", "}"):
            return None
        elif word in (")", "]") and i in module.pairs:
            i = module.pairs[i]
        elif word == ",":
            argument += 1
        elif word in ("(", "["):
            head = module.callee(i) if word == "(" else i - 1
            if head in module.declarations or not module.is_name(head):
                return None
            name = module.word(head)
            symbol = index.resolve(module, head)
            if word == "[":
                if not symbol or not symbol.type_params:
                    return None
                label, params = symbol.detail, [p.name for p in symbol.type_params]
            elif symbol and symbol.kind in ("fn", "struct", "variant"):
                label, params = index.call_signature(module, head, symbol)
            elif name in SIGNATURES and head not in module.call_args:
                label = builtin_signature(index, module, head)
                params = label.partition("(")[2].partition(")")[0].split(", ")
            else:
                return None
            parameters = [{"label": param} for param in params if param]
            return {"signatures": [{"label": label, "parameters": parameters}],
                    "activeSignature": 0, "activeParameter": min(argument, max(0, len(parameters) - 1))}
        i -= 1
    return None


def project_index(path: Path, opened: Documents, method: str) -> Index:
    module = parse(read_document(path, opened))
    try:
        files = source_paths(path, opened)
        modules = [module]
        modules.extend(parse(read_document(p, opened)) for p in sorted(files - {path}))
        return Index(modules)
    except (OSError, ValueError) as exc:
        if method in ("rename", "codeAction"):
            raise ValueError(f"Cannot load package for {method}: {exc}") from exc
        return Index([module])


def hierarchy_item(symbol: Symbol) -> dict:
    doc = symbol.module.doc
    item = describe(symbol)
    # Only contiguous standalone /// lines belong to the declaration in Gordan.
    line = item["range"]["start"]["line"]
    if not doc.text[doc.lines[line]:symbol.start].strip():
        while line and (previous := doc.line_text(line - 1)).lstrip().startswith("///"):
            line -= 1
            item["range"]["start"] = doc.position(doc.lines[line] + previous.index("///"))
    return {"uri": doc.uri, **item}


def incoming_sites(index: Index, symbol: Symbol, opened: Documents,
                   folders: set[Path]) -> Iterator[tuple[Symbol, Token]]:
    for area, caller_index in reference_indexes(index, symbol.module, opened, folders, strict=False):
        if caller_index.ambiguous_declaration(symbol):
            continue
        for module in caller_index.modules:
            # Only the caller's own compilation unit can confirm the binding.
            if source_area(file_path(module.doc.uri)) != area:
                continue
            for i, caller in module.callers.items():
                if (caller_index.global_symbol(module, module.word(i)) is symbol
                        and caller_index.function_at(module, i) is symbol
                        and not caller_index.ambiguous_declaration(caller)):
                    yield caller, module.tokens[i]


def call_hierarchy(action: str, item: dict, opened: Documents, folders: set[Path]) -> list:
    path = file_path(item["uri"])
    if path not in opened and (path.suffix != ".gd" or not path.is_file()):
        return []
    try:
        index = project_index(path, opened, action)
    except (OSError, ValueError):
        return []
    module = index.modules[0]
    symbol = module.globals.get(item["name"])
    # A body edit can change the enclosing range without moving the declaration.
    if (not symbol or symbol.kind != "fn" or index.ambiguous_declaration(symbol)
            or item["kind"] != SYMBOL_KINDS["fn"]
            or item["selectionRange"] != token_range(module.doc, symbol.token)):
        return []

    incoming = action == "incomingCalls"
    if incoming:
        sites = incoming_sites(index, symbol, opened, folders)
    else:
        sites = ((callee, module.tokens[i]) for i, caller in module.callers.items()
                 if caller is symbol and (callee := index.function_at(module, i)))
    grouped = defaultdict(set)
    for other, token in sites:
        grouped[other].add(token)
    result = []
    for other in sorted(grouped, key=lambda s: (s.module.doc.uri, s.start)):
        doc = other.module.doc if incoming else module.doc
        ranges = [token_range(doc, t) for t in sorted(grouped[other], key=lambda t: t.start)]
        result.append({"from" if incoming else "to": hierarchy_item(other), "fromRanges": ranges})
    return result


def inlay_hints(index: Index, span: dict) -> list:
    module = index.modules[0]
    doc = module.doc
    start, end = doc.offsets(span)
    hints = []
    # A fold registers both binders before visiting any nested bounds.
    for _, symbol in sorted(module.declarations.items()):
        if symbol.kind != "binding" and symbol.initializer is None:
            continue
        offset = symbol.token.end
        if start <= offset < end and (name := index.value_type(symbol)):
            hints.append({"position": doc.position(offset), "label": f": {name}", "kind": 1})
    return hints


def semantic_kind(index: Index, module: Module, i: int) -> tuple[str, int] | None:
    if i in module.import_keywords or i in module.fallbacks:
        return "keyword", 0
    if module.word(i) == "assert" and module.word(i - 1) == "ghost":
        return "keyword", 0
    if i in module.postconditions:
        return "variable", MODIFIERS["readonly"]
    symbol = index.resolve(module, i)
    if symbol:
        flags = 0
        if i in module.declarations or i in module.alias_declarations:
            flags |= MODIFIERS["declaration"]
        elif not symbol.scope and not symbol.owner and symbol.name in index.ambiguous:
            return None
        if symbol.kind in ("const", "let", "param", "binding", "field"):
            flags |= MODIFIERS["readonly"]
        return SEMANTIC_KINDS[symbol.kind], flags
    if module.word(i - 1) != ".":
        name = module.word(i)
        if name in BUILTINS and module.word(i + 1) == "(":
            return "function", MODIFIERS["defaultLibrary"]
        if name in PRIMITIVE_NAMES:
            return "type", MODIFIERS["defaultLibrary"]
    return None


def semantic_tokens(index: Index, start: int, end: int) -> dict:
    module = index.modules[0]
    data = []
    if start == end:
        return {"data": data}
    # Include identifiers crossing either boundary, even inside a qualified name.
    first = max(0, bisect_right(module.starts, start) - 1)
    stop = bisect_left(module.starts, end)
    previous_line = previous_offset = 0
    for i in range(first, stop):
        token = module.tokens[i]
        if token.kind != "name" or token.end <= start:
            continue
        resolved = semantic_kind(index, module, i)
        if not resolved:
            continue
        offset = token.start
        parts = token.text.split("::")
        for j, part in enumerate(parts):
            # Gordan identifiers are ASCII, but preceding literals can contain non-BMP text.
            length = len(part)
            if offset < end and start < offset + length:
                kind, flags = resolved if j == len(parts) - 1 else ("namespace", 0)
                line, delta = module.doc.line_column(offset, column_from=previous_offset)
                data.extend((line - previous_line, delta, length, TOKEN_TYPES[kind], flags))
                previous_line, previous_offset = line, offset
            offset += length + 2
    return {"data": data}


def feature(method: str, params: dict, path: Path, opened: Documents, hierarchical: bool, folders: set[Path]):
    doc = opened[path]
    if method == "formatting":
        try:
            text = format_source(doc.text)
        except ValueError:
            return []
        if text == doc.text:
            return []
        return [{"range": doc.span(0, len(doc.text)), "newText": text}]
    if method == "documentSymbol":
        return document_symbols(parse(doc), hierarchical)
    if method == "inlayHint":
        return inlay_hints(project_index(path, opened, method), params["range"])
    if method in ("semanticTokens/full", "semanticTokens/range"):
        start, end = doc.offsets(params["range"]) if method == "semanticTokens/range" else (0, len(doc.text))
        return semantic_tokens(project_index(path, opened, method), start, end)

    offset = doc.offset(params["position"])
    index = project_index(path, opened, method)
    module = index.modules[0]
    if method == "completion":
        return completion(index, module, offset)
    if method == "signatureHelp":
        return signature_help(index, module, offset)

    i = module.name_at(offset)
    if method == "prepareCallHierarchy":
        function = index.function_at(module, i) if i is not None else None
        return [hierarchy_item(function)] if function else None
    if i in module.postconditions:
        function = module.postconditions[i]
        if method == "definition":
            return location(doc, function.token)
        if method == "hover" and function.type_ref:
            return {"contents": {"kind": "plaintext", "value": f"result: {function.type_ref}"},
                    "range": token_range(doc, module.tokens[i])}
    symbol = index.resolve(module, i) if i is not None else None
    if method in ("references", "rename"):
        if not symbol:
            if method == "rename":
                validate_module(index, module)
                raise ValueError("Select a Gordan declaration or reference to rename")
            return []
        return references(index, symbol, i, opened, folders, params, rename=method == "rename")
    if method == "hover" and i is not None:
        token = module.tokens[i]
        if symbol:
            if symbol.kind == "field" and module.word(i - 1) == ".":
                detail = index.detail(symbol, index.expression_type(module, i - 2))
            elif symbol.type_params and (ref := module.type_uses.get(i)):
                detail = symbol.signature(ref.args)[0]
            elif i in module.patterns or symbol.type_params:
                detail = index.call_signature(module, i, symbol)[0]
            else:
                detail = index.detail(symbol)
        elif (token.text in SIGNATURES and module.word(i - 1) != "."
              and (token.text not in PRIMITIVE_NAMES or module.word(i + 1) == "(")):
            detail = builtin_signature(index, module, i)
        else:
            return None
        return {"contents": {"kind": "plaintext", "value": detail}, "range": token_range(doc, token)}
    if not symbol:
        return None
    if method == "prepareRename":
        return prepare_rename(index, symbol, i)
    if method == "definition":
        return location(symbol.module.doc, symbol.token)
