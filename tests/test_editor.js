// Optional extension-host test. Run after building Gordan and installing the extension dependencies.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const repo = path.resolve(__dirname, "..");
const executable = path.join(repo, "bin/gordan");

if (require.main === module && process.argv[2] === "--grammar") {
    checkGrammar().catch(error => {
        console.error(error);
        process.exitCode = 1;
    });
} else if (require.main === module) {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), "gordan editor "));
    try {
        for (const dir of ["first", "second/.vscode", "profile/User"]) {
            fs.mkdirSync(path.join(root, dir), { recursive: true });
        }
        fs.writeFileSync(path.join(root, "second/.vscode/tasks.json"), JSON.stringify({
            version: "2.0.0",
            tasks: [{
                label: "gordan custom check",
                type: "gordan",
                args: ["check"],
                cwd: "nested project",
            }, {
                label: "gordan custom verify file",
                type: "gordan",
                args: ["verify", "${file}"],
                cwd: "${workspaceFolder}/nested project",
            }],
        }));
        fs.writeFileSync(path.join(root, "profile/User/settings.json"), JSON.stringify({
            "gordan.path": executable,
        }));
        const workspace = path.join(root, "test.code-workspace");
        fs.writeFileSync(workspace, JSON.stringify({
            folders: [{ path: "first" }, { path: "second" }],
            settings: { "gordan.path": "/ignored/workspace/override", "task.saveBeforeRun": "never" },
        }));
        execFileSync(process.argv[2] || "code", [
            "--wait", "--disable-workspace-trust", "--skip-welcome", "--skip-release-notes",
            `--user-data-dir=${root}/profile`, `--extensions-dir=${root}/extensions`,
            `--extensionDevelopmentPath=${repo}/editors/vscode`, `--extensionTestsPath=${__filename}`, workspace,
        ], { stdio: "inherit", timeout: 60000 });
        // The code launcher can return zero even when the extension host reported a test failure.
        assert.ok(fs.existsSync(path.join(root, "first/passed")), "VS Code did not finish the extension test");
        const logsDir = path.join(root, "profile/logs");
        if (fs.existsSync(logsDir)) {
            const stack = [logsDir];
            while (stack.length > 0) {
                const dir = stack.pop();
                for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
                    const full = path.join(dir, entry.name);
                    if (entry.isDirectory()) {
                        stack.push(full);
                    } else if (entry.name === "tasks.log") {
                        const text = fs.readFileSync(full, "utf8");
                        assert.ok(!text.includes("no registered task type 'gordan'"),
                            `Unexpected unregistered task type error in tasks.log:\n${text}`);
                    }
                }
            }
        }
    } finally {
        fs.rmSync(root, { recursive: true, force: true });
    }
}

// Run with vscode-textmate >= 9.4 on NODE_PATH to test the grammar without launching VS Code.
async function checkGrammar() {
    const { loadWASM } = require("vscode-textmate/wasm");
    const wasm = fs.readFileSync(require.resolve("vscode-textmate/release/wasm/vscode-textmate.wasm"));
    const tm = await loadWASM(wasm);
    const file = path.join(repo, "editors/vscode/syntaxes/gordan.tmLanguage.json");
    const registry = new tm.Registry({
        loadGrammar: async () => tm.parseRawGrammar(fs.readFileSync(file, "utf8"), file),
    });
    const grammar = await registry.loadGrammar("source.gordan");

    function names(source) {
        let stack = tm.INITIAL;
        const result = [];
        for (const line of source.split("\n")) {
            const { tokens, ruleStack } = grammar.tokenizeLine(line, stack);
            stack = ruleStack;
            for (const token of tokens) {
                const word = line.slice(token.startIndex, token.endIndex);
                if (word === "use" || word === "as" || word.includes("::")) {
                    result.push([word, token.scopes.at(-1)]);
                }
            }
        }
        return result;
    }

    assert.deepEqual(names(`// header
use // target
geo::math::use; use as::convert // name
as // alias
as;
fn main() { use(as()); }`), [
        ["use", "keyword.control.import.gordan"], ["geo::math::use", "entity.name.namespace.gordan"],
        ["use", "keyword.control.import.gordan"], ["as::convert", "entity.name.namespace.gordan"],
        ["as", "keyword.control.import.gordan"], ["as", "entity.name.alias.gordan"],
        ["use", "entity.name.function.call.gordan"], ["as", "entity.name.function.call.gordan"],
    ]);
    for (const prefix of ["", "use math::clamp as cap; ", "use math::clamp as\n"]) {
        assert.deepEqual(names(prefix + "fn use() {} fn as() {}").slice(-2), [
            ["use", "entity.name.function.gordan"], ["as", "entity.name.function.gordan"],
        ]);
    }
    for (const name of ["count_ones", "leading_zeros", "trailing_zeros", "swap_bytes", "reverse_bits", "rotl", "rotr"]) {
        const args = name.startsWith("rot") ? "x, k" : "x";
        const line = `let ${name} = bits::${name}(${name}(${args}));`;
        const calls = grammar.tokenizeLine(line, tm.INITIAL).tokens
            .filter(token => token.scopes.at(-1) === "support.function.builtin.gordan");
        assert.deepEqual(calls.map(token => token.startIndex), [line.lastIndexOf(name)]);
    }
}

function once(event, matches) {
    return new Promise(resolve => {
        const listener = event(value => {
            if (!matches(value)) return;
            listener.dispose();
            resolve(value);
        });
    });
}

async function checkLanguageFeatures(vscode, editor, helper) {
    const { document } = editor;
    const provide = (feature, ...args) =>
        vscode.commands.executeCommand(`vscode.execute${feature}Provider`, document.uri, ...args);

    function span(fragment, name = fragment, doc = document) {
        const text = doc.getText();
        const offset = text.indexOf(fragment);
        assert.ok(offset >= 0 && offset === text.lastIndexOf(fragment), `Expected one occurrence of ${fragment}`);
        assert.ok(fragment.includes(name), name);
        const start = doc.positionAt(offset + fragment.indexOf(name));
        return new vscode.Range(start, start.translate(0, name.length));
    }

    async function hover(range, text) {
        const results = await provide("Hover", range.start);
        // The language client escapes plaintext for display as Markdown.
        const expected = new vscode.MarkdownString().appendText(text).value;
        assert.ok(results.some(h => h.range?.isEqual(range) && h.contents.some(c => c.value.includes(expected))),
            `Missing hover for ${document.getText(range)}: ${text}`);
    }

    async function locations(feature, use, ...expected) {
        const results = await provide(feature, use.start);
        assert.equal(results.length, expected.length, `${feature} of ${document.getText(use)}`);
        for (const [doc, range] of expected) {
            assert.ok(results.some(r => r.uri.fsPath === doc.fileName && r.range.isEqual(range)),
                `Missing ${feature} at ${doc.fileName}:${range.start.line + 1}`);
        }
    }

    const contract = span("order::le[i64]", "order::le");
    const call = span("order::le[f64]", "order::le");
    const declared = span("pure fn order::le", "order::le", helper);
    const symbols = await vscode.commands.executeCommand("vscode.executeDocumentSymbolProvider", helper.uri);
    const pure = symbols.find(s => s.name === "order::le");
    assert.ok(pure.range.contains(span("pure fn", "pure", helper)));
    assert.ok(pure.selectionRange.isEqual(declared));
    await hover(contract, "pure fn order::le[i64]");
    await locations("Definition", contract, [helper, declared]);
    await locations("Reference", contract, [helper, declared], [document, contract], [document, call]);
    const predicate = await provide("SignatureHelp", span("measured, 1.5", "1.5").start);
    assert.equal(predicate.activeParameter, 1);
    assert.equal(predicate.signatures[0].parameters[1].label, "b: f64");

    const current = span("xs);", "xs");
    const modified = span("modifies flags, xs;", "xs");
    await hover(modified, "xs: vecf");
    await locations("Reference", modified, [document, span("xs: vecf", "xs")], [document, modified],
        [document, span("old(xs)", "xs")], [document, current]);
    await hover(span("permutation"), "same array type");
    const permutation = await provide("SignatureHelp", current.start);
    assert.equal(permutation.activeParameter, 1);
    assert.match(permutation.signatures[0].label, /permutation\(.*vecf.*\) -> bool/);

    const seed = span("= acc,", "acc");
    const step = span("acc + i", "acc");
    const index = span("i in", "i");
    const binder = span("acc =", "acc");
    const outer = span("const acc", "acc", helper);
    for (const use of [span("..acc", "acc"), seed, span("total + acc", "acc")]) {
        await locations("Definition", use, [helper, outer]);
    }
    await locations("Definition", step, [document, binder]);
    await locations("Definition", span("+ i)", "i"), [document, index]);
    await locations("Reference", step, [document, binder], [document, step]);
    const before = await provide("CompletionItem", seed.start);
    assert.ok(before.items.some(c => c.label === "acc" && c.kind === vscode.CompletionItemKind.Constant));
    assert.ok(!before.items.some(c => c.label === "i"));
    const inside = await provide("CompletionItem", step.start);
    for (const name of ["i", "acc"]) {
        assert.ok(inside.items.some(c => c.label === name && c.detail === `${name}: i64`));
    }
    const fold = await provide("SignatureHelp", step.start);
    assert.equal(fold.activeParameter, 2);
    assert.match(fold.signatures[0].label, /^fold_left\(/);

    const field = span("pair.value", "value");
    const legend = await vscode.commands.executeCommand("vscode.provideDocumentSemanticTokensLegend", document.uri);
    const { data } = await vscode.commands.executeCommand("vscode.provideDocumentSemanticTokens", document.uri);
    const tokens = new Map();
    let line = 0;
    let column = 0;
    for (let i = 0; i < data.length; i += 5) {
        line += data[i];
        column = (data[i] ? 0 : column) + data[i + 1];
        const flags = legend.tokenModifiers.filter((_, bit) => data[i + 4] & (1 << bit));
        tokens.set(document.offsetAt(new vscode.Position(line, column)),
            [data[i + 2], legend.tokenTypes[data[i + 3]], ...flags.sort()]);
    }
    for (const [range, ...role] of [
        [span("copy[T]", "T"), "typeParameter", "declaration"],
        [current, "parameter", "readonly"], [binder, "variable", "declaration", "readonly"],
        [step, "variable", "readonly"], [field, "property", "readonly"],
        [span("Some(pair)", "Some"), "enumMember"], [span("sqrt(2.25e0)", "sqrt"), "function", "defaultLibrary"],
    ]) {
        const name = document.getText(range);
        assert.deepEqual(tokens.get(document.offsetAt(range.start)), [name.length, ...role], name);
    }
    await hover(span("sqrt(2.25e0)", "sqrt"), "f64) -> f64");
    await hover(field, "value: f64");
    await locations("Definition", field, [helper, span("value: B", "value", helper)]);
    const fields = await provide("CompletionItem", field.start);
    for (const detail of ["key: str", "value: f64"]) {
        assert.ok(fields.items.some(c => c.kind === vscode.CompletionItemKind.Field && c.detail === detail), detail);
    }
    const types = await provide("CompletionItem", span("f64]]", "f64").start);
    assert.ok(types.items.some(c => c.label === "f64"));
    assert.ok(!types.items.some(c => c.label === "sqrt"));
    const hints = await provide("InlayHint", new vscode.Range(span("fn inspect").start,
        document.lineAt(document.lineCount - 1).range.end));
    for (const [range, type] of [
        [span("let total", "total"), "i64"], [index, "i64"], [binder, "i64"],
        [span("Some(pair)", "pair"), "Pair[str, f64]"], [span("let measured", "measured"), "f64"],
        [span("let ok", "ok"), "bool"],
    ]) {
        assert.ok(hints.some(h => h.label === `: ${type}` && h.position.isEqual(range.end)), document.getText(range));
    }

    // The emoji before sqrt makes the compiler's byte position differ from VS Code's UTF-16 column.
    const error = () => vscode.languages.getDiagnostics(document.uri).find(d => d.source === "gordanc");
    for (const [range, message] of [
        [span("2.25e0"), /expected f64/], [current, /expected vecf/], [binder, /duplicate local binding/],
    ]) {
        const original = document.getText(range);
        const reported = once(vscode.languages.onDidChangeDiagnostics, error);
        assert.ok(await editor.edit(edit => edit.replace(range, "n")));
        await reported;
        const diagnostic = error();
        assert.equal(diagnostic.severity, vscode.DiagnosticSeverity.Error);
        assert.match(diagnostic.message, message);
        const replacement = new vscode.Range(range.start, range.start.translate(0, 1));
        assert.ok(diagnostic.range.isEqual(replacement), original);
        const cleared = once(vscode.languages.onDidChangeDiagnostics, () => !error());
        assert.ok(await editor.edit(edit => edit.replace(replacement, original)));
        await cleared;
    }

    const local = await provide("DocumentRename", step.start, "subtotal");
    assert.ok(await vscode.workspace.applyEdit(local));
    assert.ok(document.getText().includes("0..acc, subtotal = acc, subtotal + i"));
    assert.ok(document.getText().includes("total + acc"));
    const rename = await provide("DocumentRename", contract.start, "order::before");
    assert.ok(await vscode.workspace.applyEdit(rename));
    assert.ok(helper.getText().includes("pure fn order::before[T]"));
    assert.ok(document.getText().includes("requires order::before[i64]"));
    assert.ok(document.getText().includes("order::before[f64]"));
    const renamed = span("order::before[f64]", "order::before");
    const selected = await vscode.commands.executeCommand("vscode.provideDocumentRangeSemanticTokens",
        document.uri, renamed);
    const expected = new vscode.SemanticTokensBuilder(legend);
    expected.push(span("order::before[f64]", "order"), "namespace");
    expected.push(span("order::before[f64]", "before"), "function");
    assert.deepEqual(selected.data, expected.build().data);
    const formal = await vscode.commands.executeCommand("vscode.executeDocumentRenameProvider", helper.uri,
        span("before[T]", "T", helper).start, "Item");
    assert.equal(formal.size, 1);
    assert.ok(await vscode.workspace.applyEdit(formal));
    assert.ok(helper.getText().includes("before[Item](a: Item, b: Item)"));
    assert.ok(helper.getText().includes("Maybe[T] { Some(T)"));
    assert.ok(await helper.save());
    assert.ok(await document.save());
}

exports.run = async () => {
    const vscode = require("vscode");
    const [first, second] = vscode.workspace.workspaceFolders;
    const project = path.join(second.uri.fsPath, "nested project");
    const main = path.join(project, "src/main.gd");
    const helper = path.join(project, "src/helper.gd");
    fs.mkdirSync(path.dirname(main), { recursive: true });
    fs.writeFileSync(path.join(project, "gordan.toml"), '[package]\nname = "demo"\nversion = "0.1.0"\n');
    fs.writeFileSync(helper, `fn helper() -> i64 ensures result == 42; { return 42; }
const acc: i64 = 3;
pure fn order::le[T](a: T, b: T) -> bool { return a <= b; }
struct Pair[A, B] { key: A, value: B }
enum Maybe[T] { Some(T), None }
`);
    fs.writeFileSync(main, `fn main() { let answer = copy[i64](helper()); assert(answer == 42); copy[str]("text"); let scale = sqrt(2.25); assert(scale == 1.5); }
fn test_ok() { main(); }
fn copy[T](x:T)->T ensures result == x; { return x; }
fn inspect(xs: vecf, flags: buf, n: i64)
    requires order::le[i64](0, n);
    modifies flags, xs;
    ghost ensures permutation(old(xs), xs);
{
    let total = fold_left(i in 0..acc, acc = acc, acc + i);
    let count = total + acc;
    let data = Some[Pair[str, f64]](Pair[str, f64]("🌱", sqrt(2.25e0)));
    match data {
        Some(pair) => {
            let measured = pair.value;
            let ok = order::le[f64](measured, 1.5);
        }
        None => {}
    }
}
`);

    async function run(action, code = 0) {
        const exit = once(vscode.tasks.onDidEndTaskProcess, e => e.execution.task.definition.type === "gordan");
        await vscode.commands.executeCommand(`gordan.${action}`);
        const { execution, exitCode } = await exit;
        assert.equal(exitCode, code, action);
        assert.ok(execution.task.execution instanceof vscode.CustomExecution, action);
        assert.equal(vscode.workspace.getConfiguration("gordan").get("path"), executable);
        return execution.task;
    }

    const editor = await vscode.window.showTextDocument(vscode.Uri.file(main));
    editor.selection = new vscode.Selection(0, 22, 0, 22);
    const task = await run("verifyFunction");
    assert.equal(task.scope.uri.fsPath, second.uri.fsPath);
    assert.equal(task.definition.cwd, project);
    assert.deepEqual(task.definition.args, ["verify", "--function", "main"]);
    const range = editor.document.lineAt(0).range;
    const hints = await vscode.commands.executeCommand("vscode.executeInlayHintProvider", editor.document.uri, range);
    assert.ok(hints.some(h => h.label === ": i64" && h.position.isEqual(range.start.translate(0, 22))));
    const scale = editor.document.lineAt(0).text.indexOf("scale") + "scale".length;
    assert.ok(hints.some(h => h.label === ": f64" && h.position.isEqual(range.start.translate(0, scale))));
    const symbols = await vscode.commands.executeCommand("vscode.executeWorkspaceSymbolProvider", "helper");
    assert.ok(symbols.some(s => s.name === "helper" && s.location.uri.fsPath === helper));
    editor.selection = new vscode.Selection(2, 7, 2, 7);
    const family = await run("verifyFunction");
    assert.deepEqual(family.definition.args, ["verify", "--function", "copy"]);
    await checkLanguageFeatures(vscode, editor, await vscode.workspace.openTextDocument(vscode.Uri.file(helper)));
    await run("verifyProject");
    await run("build");
    await run("test");

    const warning = () => vscode.languages.getDiagnostics(editor.document.uri)
        .some(d => d.source === "gordan lint" && d.code === "self-assignment");
    const linted = once(vscode.languages.onDidChangeDiagnostics, warning);
    await editor.edit(edit => edit.insert(new vscode.Position(0, 0),
        "fn needs_work() { var x = 3; x = x; }\n"));
    await linted;
    const cleared = once(vscode.languages.onDidChangeDiagnostics, () => !warning());
    await vscode.workspace.getConfiguration("gordan").update("lint", "off", vscode.ConfigurationTarget.Workspace);
    await cleared;
    const started = [];
    const listener = vscode.tasks.onDidStartTask(e => started.push(e.execution.task.name));
    await vscode.commands.executeCommand("gordan.build");
    assert.ok(editor.document.isDirty);
    await editor.document.save();

    const bad = path.join(first.uri.fsPath, "反例 #1: ; $.gd");
    fs.writeFileSync(bad, "fn bad() { assert(false); }\n");
    const { document } = await vscode.window.showTextDocument(vscode.Uri.file(bad));
    const marker = once(vscode.languages.onDidChangeDiagnostics, () =>
        vscode.languages.getDiagnostics(document.uri).some(d =>
            d.source === "gordan" && d.message.includes("counterexample") &&
            d.range.start.isEqual(new vscode.Position(0, 11))));
    const verify = await run("verifyFile", 1);
    assert.equal(verify.scope.uri.fsPath, first.uri.fsPath);
    await marker;
    listener.dispose();
    assert.deepEqual(started, [verify.name], "A dirty build or saving the file started an extra task");

    // Multibyte UTF-8 line + long CJK/spaces/quotes path (immune to PTY wrap & byte-column offset).
    const padCount = Math.max(1, 68 - first.uri.fsPath.length);
    const longCjkDir = path.join(first.uri.fsPath, "p".repeat(padCount), "测试 目录");
    fs.mkdirSync(longCjkDir, { recursive: true });
    const longCjkFile = path.join(longCjkDir, `反例 "引号" '1' #2.gd`);
    const mbLine = 'fn mb_bad() { let s = "中文🌱"; assert(false); }\n';
    fs.writeFileSync(longCjkFile, mbLine);
    const mbEditor = await vscode.window.showTextDocument(vscode.Uri.file(longCjkFile));
    const expectedUtf16Col = mbLine.indexOf("assert");
    const mbMarker = once(vscode.languages.onDidChangeDiagnostics, () =>
        vscode.languages.getDiagnostics(mbEditor.document.uri).some(d =>
            d.source === "gordan" && d.message.includes("counterexample") &&
            d.range.start.isEqual(new vscode.Position(0, expectedUtf16Col)) &&
            d.range.end.isEqual(new vscode.Position(0, expectedUtf16Col + "assert".length))));
    await run("verifyFile", 1);
    await mbMarker;
    const gordanDiagPaths = vscode.languages.getDiagnostics()
        .filter(([, list]) => list.some(d => d.source === "gordan"))
        .map(([uri]) => uri.fsPath);
    assert.deepEqual(gordanDiagPaths, [longCjkFile], `Unexpected phantom diagnostic URIs: ${JSON.stringify(gordanDiagPaths)}`);

    // Fixing the proof and re-running clears previous task diagnostics.
    const fixedRange = mbEditor.document.lineAt(0).range;
    assert.ok(await mbEditor.edit(edit => edit.replace(fixedRange, 'fn mb_bad() { let s = "中文🌱"; assert(true); }')));
    assert.ok(await mbEditor.document.save());
    await run("verifyFile", 0);
    assert.equal(vscode.languages.getDiagnostics(mbEditor.document.uri).filter(d => d.source === "gordan").length, 0);

    // Custom "type": "gordan" tasks in .vscode/tasks.json resolve relative cwd and VS Code variables (${workspaceFolder}, ${file}).
    const fetched = await vscode.tasks.fetchTasks({ type: "gordan" });
    const custom = fetched.find(t => t.name === "gordan custom check");
    assert.ok(custom, `Custom gordan task not fetched: ${JSON.stringify(fetched.map(t => t.name))}`);
    const customDone = once(vscode.tasks.onDidEndTaskProcess, e => e.execution.task.name === "gordan custom check");
    await vscode.tasks.executeTask(custom);
    const customResult = await customDone;
    assert.equal(customResult.exitCode, 0, "custom gordan task failed");

    const customVar = fetched.find(t => t.name === "gordan custom verify file");
    assert.ok(customVar, `Custom gordan var task not fetched: ${JSON.stringify(fetched.map(t => t.name))}`);
    await vscode.window.showTextDocument(vscode.Uri.file(bad));
    const customVarDone = once(vscode.tasks.onDidEndTaskProcess, e => e.execution.task.name === "gordan custom verify file");
    await vscode.tasks.executeTask(customVar);
    assert.equal((await customVarDone).exitCode, 1, "custom gordan verify ${file} should report counterexample");
    assert.ok(vscode.languages.getDiagnostics(vscode.Uri.file(bad)).some(d =>
        d.source === "gordan" && d.message.includes("counterexample") &&
        d.range.start.isEqual(new vscode.Position(0, 11))));

    fs.writeFileSync(path.join(first.uri.fsPath, "passed"), "");
};
