const childProcess = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { StringDecoder } = require("node:string_decoder");
const vscode = require("vscode");
const { LanguageClient } = require("vscode-languageclient/node");

const ERROR_LINE = /^(.+?):(\d+):(\d+): error: (.+)$/;
const MANIFEST_FILES = ["gordon.toml", "gordan.toml"];
const PROJECT_FILES = [...MANIFEST_FILES, "gordon.lock", "gordan.lock"];

let client;
let latestTaskRun = 0;
const activeTasks = new Set();

function byteColumnToUtf16(lineText, column) {
    const target = Math.max(0, column - 1);
    let bytes = 0;
    let utf16 = 0;
    for (const ch of lineText) {
        const width = Buffer.byteLength(ch, "utf8");
        if (bytes + width > target) break;
        bytes += width;
        utf16 += ch.length;
    }
    return utf16;
}

function diagnosticRange(lines, line, column) {
    const row = Math.max(0, line - 1);
    if (!lines) {
        const start = Math.max(0, column - 1);
        return new vscode.Range(row, start, row, start);
    }
    if (row >= lines.length) {
        const lastRow = Math.max(0, lines.length - 1);
        const end = (lines[lastRow] ?? "").length;
        return new vscode.Range(lastRow, end, lastRow, end);
    }
    const text = lines[row];
    const start = byteColumnToUtf16(text, column);
    const rest = text.slice(start);
    const ident = /^[a-zA-Z_][a-zA-Z_0-9]*/.exec(rest);
    let end = start;
    if (ident) {
        end += ident[0].length;
    } else if (rest.length > 0) {
        end += rest.codePointAt(0) > 0xffff ? 2 : 1;
    }
    return new vscode.Range(row, start, row, end);
}

function parseErrorLine(rawLine, cwd) {
    const line = rawLine.endsWith("\r") ? rawLine.slice(0, -1) : rawLine;
    const match = ERROR_LINE.exec(line);
    if (!match) return null;
    const filePath = path.resolve(cwd, match[1]);
    return {
        filePath,
        line: Number(match[2]),
        column: Number(match[3]),
        message: match[4],
    };
}

function formatTerminalChunk(text, state) {
    let out = "";
    for (let i = 0; i < text.length; i++) {
        const ch = text[i];
        if (ch === "\n" && !state.prevCR) out += "\r\n";
        else out += ch;
        state.prevCR = ch === "\r";
    }
    return out;
}

function killProcess(child, signal, includeGroup = false) {
    if (!child) return;
    const exited = child.exitCode !== null || child.signalCode !== null;
    if (exited && !includeGroup) return;
    if (process.platform !== "win32" && typeof child.pid === "number") {
        try {
            process.kill(-child.pid, signal);
            return;
        } catch (error) {
            if (error.code === "ESRCH") return;
        }
    }
    if (exited) return;
    try {
        child.kill(signal);
    } catch {
        // Process already exited.
    }
}

async function readLines(filePath, cache) {
    if (cache.has(filePath)) return cache.get(filePath);
    let text = null;
    try {
        text = await fs.promises.readFile(filePath, "utf8");
    } catch {
        const open = vscode.workspace.textDocuments.find(doc => doc.uri.scheme === "file" && doc.fileName === filePath);
        if (open) text = open.getText();
    }
    const lines = text === null ? null : text.split(/\r\n?|\n/);
    cache.set(filePath, lines);
    return lines;
}

async function publishTaskDiagnostics(records, diagnostics, isCurrent) {
    if (records.length === 0) return;
    const cache = new Map();
    const grouped = new Map();
    const seen = new Map();
    for (const record of records) {
        if (!isCurrent()) return;
        let keys = seen.get(record.filePath);
        if (!keys) {
            keys = new Set();
            seen.set(record.filePath, keys);
        }
        const key = `${record.line}:${record.column}:${record.message}`;
        if (keys.has(key)) continue;
        keys.add(key);

        const lines = await readLines(record.filePath, cache);
        if (!isCurrent()) return;
        const range = diagnosticRange(lines, record.line, record.column);
        const item = new vscode.Diagnostic(range, record.message, vscode.DiagnosticSeverity.Error);
        item.source = "gordon";
        let list = grouped.get(record.filePath);
        if (!list) {
            list = [];
            grouped.set(record.filePath, list);
        }
        list.push(item);
    }
    if (!isCurrent()) return;
    const entries = [];
    for (const [filePath, list] of grouped) {
        entries.push([vscode.Uri.file(filePath), list]);
    }
    diagnostics.set(entries);
}

function createTaskTerminal(command, args, cwd, diagnostics) {
    const writeEmitter = new vscode.EventEmitter();
    const closeEmitter = new vscode.EventEmitter();
    const terminalState = { prevCR: false };
    const records = [];
    let child;
    let killTimer;
    let cancelled = false;
    let closed = false;
    let finished = false;
    let runId = 0;

    function clearKillTimer() {
        if (killTimer) {
            clearTimeout(killTimer);
            killTimer = undefined;
        }
    }

    function finish(code) {
        if (finished) return;
        finished = true;
        clearKillTimer();
        closeEmitter.fire(code);
        writeEmitter.dispose();
        closeEmitter.dispose();
    }

    function attachStream(stream) {
        const decoder = new StringDecoder("utf8");
        let buffer = "";
        stream.on("data", chunk => {
            const text = decoder.write(chunk);
            if (!text) return;
            if (!finished) writeEmitter.fire(formatTerminalChunk(text, terminalState));
            buffer += text;
            let nl;
            while ((nl = buffer.indexOf("\n")) >= 0) {
                const parsed = parseErrorLine(buffer.slice(0, nl), cwd);
                if (parsed) records.push(parsed);
                buffer = buffer.slice(nl + 1);
            }
        });
        return () => {
            const tail = decoder.end();
            if (tail) {
                if (!finished) writeEmitter.fire(formatTerminalChunk(tail, terminalState));
                buffer += tail;
            }
            if (buffer.length > 0) {
                for (const line of buffer.split("\n")) {
                    const parsed = parseErrorLine(line, cwd);
                    if (parsed) records.push(parsed);
                }
                buffer = "";
            }
        };
    }

    return {
        onDidWrite: writeEmitter.event,
        onDidClose: closeEmitter.event,
        open() {
            runId = ++latestTaskRun;
            diagnostics.clear();
            try {
                child = childProcess.spawn(command, args, {
                    cwd,
                    stdio: ["ignore", "pipe", "pipe"],
                    detached: process.platform !== "win32",
                    windowsHide: true,
                });
            } catch (error) {
                closed = true;
                writeEmitter.fire(`Gordon: ${error.message}\r\n`);
                finish(1);
                return;
            }
            activeTasks.add(child);
            const flushOut = attachStream(child.stdout);
            const flushErr = attachStream(child.stderr);

            child.on("error", error => {
                closed = true;
                activeTasks.delete(child);
                clearKillTimer();
                if (!finished) writeEmitter.fire(`Gordon: ${error.message}\r\n`);
                finish(1);
            });
            child.on("close", async code => {
                closed = true;
                activeTasks.delete(child);
                clearKillTimer();
                flushOut();
                flushErr();
                try {
                    const isCurrent = () => !cancelled && runId === latestTaskRun;
                    if (isCurrent()) {
                        await publishTaskDiagnostics(records, diagnostics, isCurrent);
                    }
                } finally {
                    finish(code ?? 1);
                }
            });
        },
        handleInput(data) {
            if (data === "\x03" && child && !closed) {
                cancelled = true;
                if (!finished) writeEmitter.fire("^C\r\n");
                killProcess(child, process.platform === "win32" ? "SIGTERM" : "SIGINT", true);
            }
        },
        close() {
            cancelled = true;
            if (child && !closed) {
                killProcess(child, "SIGTERM", true);
                if (!killTimer) {
                    killTimer = setTimeout(() => {
                        killTimer = undefined;
                        if (!closed) killProcess(child, "SIGKILL", true);
                    }, 1000);
                    killTimer.unref?.();
                }
            }
        },
    };
}

function resolveTaskCwd(rawCwd, scope) {
    const folderPath = typeof scope === "object" && scope?.uri?.scheme === "file"
        ? scope.uri.fsPath : vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
    const baseCwd = folderPath ?? os.homedir();
    return rawCwd ? (path.isAbsolute(rawCwd) ? rawCwd : path.resolve(baseCwd, rawCwd)) : baseCwd;
}

function createTask(command, definition, scope, name, diagnostics, cwd = definition.cwd, useResolvedDefinition = false) {
    const execution = new vscode.CustomExecution(async resolvedDefinition => {
        if (useResolvedDefinition && resolvedDefinition && typeof resolvedDefinition === "object") {
            const args = Array.isArray(resolvedDefinition.args) &&
                resolvedDefinition.args.every(arg => typeof arg === "string")
                ? resolvedDefinition.args : definition.args;
            const rawCwd = typeof resolvedDefinition.cwd === "string"
                ? resolvedDefinition.cwd : definition.cwd;
            return createTaskTerminal(command, args, resolveTaskCwd(rawCwd, scope), diagnostics);
        }
        return createTaskTerminal(command, definition.args, cwd, diagnostics);
    });
    return new vscode.Task(definition, scope, name, "Gordon", execution, []);
}

function resolveGordonTask(command, task, diagnostics) {
    const def = task.definition;
    if (def.type !== "gordon" || !Array.isArray(def.args) ||
        !def.args.every(arg => typeof arg === "string") ||
        (def.cwd !== undefined && typeof def.cwd !== "string")) {
        return undefined;
    }
    const scope = task.scope ?? vscode.TaskScope.Workspace;
    const resolved = createTask(command, def, scope, task.name, diagnostics,
        resolveTaskCwd(def.cwd, scope), true);
    if (task.detail !== undefined) resolved.detail = task.detail;
    if (task.group !== undefined) resolved.group = task.group;
    if (task.presentationOptions !== undefined) resolved.presentationOptions = task.presentationOptions;
    return resolved;
}

async function findProject(folder, document) {
    let dir = document ? vscode.Uri.joinPath(document.uri, "..") : folder.uri;
    for (;;) {
        for (const name of MANIFEST_FILES) {
            try {
                const manifest = await vscode.workspace.fs.stat(vscode.Uri.joinPath(dir, name));
                if (manifest.type & vscode.FileType.File) return dir.fsPath;
            } catch (error) {
                if (error.code !== "FileNotFound") throw error;
            }
        }
        if (dir.fsPath === folder.uri.fsPath || dir.path === "/") return;
        dir = vscode.Uri.joinPath(dir, "..");
    }
}

async function runTask(command, action, diagnostics) {
    const editor = vscode.window.activeTextEditor;
    const document = editor?.document;
    const fromSource = action === "verifyFile" || action === "verifyFunction";
    if ((document && document.uri.scheme !== "file") ||
        (fromSource && document?.languageId !== "gordon")) {
        throw new Error("Open a saved Gordon source file first.");
    }

    const folders = vscode.workspace.workspaceFolders;
    let folder = document ? vscode.workspace.getWorkspaceFolder(document.uri) : folders?.[0];
    if (!document && folders?.length > 1) {
        folder = await vscode.window.showWorkspaceFolderPick();
        if (!folder) return;
    }
    const project = folder && action !== "verifyFile" ? await findProject(folder, document) : undefined;
    if (!fromSource && !project) {
        throw new Error("Open a file in a workspace project containing gordon.toml.");
    }

    // Project verification includes src/ and dependencies, but not tests/ or benches/.
    const singleFile = fromSource &&
        (!project || !document.fileName.startsWith(path.join(project, "src") + path.sep));
    const args = [action.startsWith("verify") ? "verify" : action];
    let name = path.basename(singleFile ? document.fileName : project);
    if (singleFile) args.push(document.fileName);
    if (action === "verifyFunction") {
        const cursor = editor.selection.active;
        const symbols = await vscode.commands.executeCommand("vscode.executeDocumentSymbolProvider", document.uri);
        const fn = symbols?.find(s => s.kind === vscode.SymbolKind.Function && s.range.contains(cursor));
        if (!fn) throw new Error("Place the cursor inside a Gordon function.");
        name = fn.name;
        args.push("--function", fn.name);
    }

    const dirty = vscode.workspace.textDocuments.find(doc => {
        if (!doc.isDirty) return false;
        if (singleFile) return doc === document;
        return doc.fileName.startsWith(project + path.sep) &&
            (doc.fileName.endsWith(".gd") || PROJECT_FILES.includes(path.basename(doc.fileName)));
    });
    if (dirty) throw new Error(`Save ${vscode.workspace.asRelativePath(dirty.uri)} before running Gordon.`);

    // In an empty window VS Code only allows tasks to start in the user's home directory.
    const cwd = singleFile ? folder?.uri.fsPath ?? os.homedir() : project;
    const task = createTask(command, { type: "gordon", args, cwd }, folder ?? vscode.TaskScope.Workspace,
        `${args[0]} ${name}`, diagnostics, cwd);
    await vscode.tasks.executeTask(task);
}

async function activate(context) {
    if (!vscode.workspace.isTrusted) return;
    const config = vscode.workspace.getConfiguration("gordon");
    const command = config.get("path", "gordon");
    const diagnostics = vscode.languages.createDiagnosticCollection("gordon-task");
    const files = vscode.workspace.createFileSystemWatcher("**/{*.gd,gordon.toml,gordan.toml}");
    context.subscriptions.push(diagnostics, files);
    client = new LanguageClient("gordon", "Gordon", { command, args: ["lsp"] }, {
        documentSelector: [{ scheme: "file", language: "gordon" }],
        initializationOptions: { lint: config.get("lint", "on") },
        synchronize: { fileEvents: files, configurationSection: "gordon.lint" },
    });
    await client.start();

    context.subscriptions.push(vscode.tasks.registerTaskProvider("gordon", {
        provideTasks: () => [],
        resolveTask: task => resolveGordonTask(command, task, diagnostics),
    }));

    for (const action of ["verifyFile", "verifyFunction", "verifyProject", "build", "test"]) {
        context.subscriptions.push(vscode.commands.registerCommand(`gordon.${action}`, async () => {
            try {
                await runTask(command, action, diagnostics);
            } catch (error) {
                vscode.window.showErrorMessage(`Gordon: ${error.message}`);
            }
        }));
    }
}

function deactivate() {
    for (const child of activeTasks) killProcess(child, "SIGTERM", true);
    activeTasks.clear();
    return client?.stop();
}

module.exports = { activate, deactivate };
