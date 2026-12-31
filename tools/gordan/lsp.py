"""Gordan language server. Stdout is exclusively for framed JSON-RPC messages."""

import argparse
import json
import logging
import sys
import threading
from pathlib import Path

from .lsp_actions import code_actions
from .lsp_document import Document, file_path
from .lsp_features import SEMANTIC_LEGEND, call_hierarchy, feature, workspace_symbols
from .lsp_project import Diagnostics, Documents

CAPABILITIES = {
    "positionEncoding": "utf-16",
    "textDocumentSync": {"openClose": True, "change": 2, "save": {"includeText": False}},
    "definitionProvider": True,
    "referencesProvider": True,
    "callHierarchyProvider": True,
    "hoverProvider": True,
    "completionProvider": {"triggerCharacters": [".", ":", "["]},
    "signatureHelpProvider": {"triggerCharacters": ["(", ",", "["]},
    "documentSymbolProvider": True,
    "semanticTokensProvider": {"legend": SEMANTIC_LEGEND, "full": True, "range": True},
    "inlayHintProvider": True,
    "workspaceSymbolProvider": True,
    "workspace": {"workspaceFolders": {"supported": True, "changeNotifications": True}},
    "documentFormattingProvider": True,
    "renameProvider": {"prepareProvider": True},
}
FEATURES = {"definition", "references", "hover", "completion", "signatureHelp",
            "documentSymbol", "semanticTokens/full", "semanticTokens/range",
            "inlayHint", "formatting", "prepareRename", "rename", "prepareCallHierarchy"}
MAX_MESSAGE = 64 * 1024 * 1024


class RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def invalid_number(value: str):
    raise ValueError(f"Invalid JSON number: {value}")


def local_folders(folders: list) -> set[Path]:
    paths = set()
    for folder in folders:
        try:
            paths.add(file_path(folder["uri"]))
        except (OSError, ValueError):
            # A client can mix local and remote folders in the same workspace.
            continue
    return paths


def read_message(stream):
    length = None
    invalid = False
    remaining = 8192
    while True:
        line = stream.readline(remaining + 1)
        if not line:
            raise EOFError
        remaining -= len(line)
        if remaining < 0:
            raise RpcError(-32700, "Header too large")
        if line in (b"\r\n", b"\n"):
            break
        name, separator, value = line.partition(b":")
        if not separator:
            invalid = True
        if name.lower() == b"content-length":
            value = value.strip()
            if length is not None or not value.isdigit() or len(value) > 9:
                invalid = True
            else:
                length = int(value)
    if length is None or length > MAX_MESSAGE:
        raise RpcError(-32700, "Missing or excessive Content-Length")
    body = stream.read(length)
    if len(body) != length:
        raise EOFError
    if invalid:
        raise RpcError(-32700, "Invalid message headers")
    try:
        return json.loads(body.decode("utf-8"), parse_constant=invalid_number)
    except (ValueError, RecursionError) as exc:
        raise RpcError(-32700, "Parse error") from exc


class Server:
    def __init__(self, output):
        self.output = output
        self.lock = threading.Lock()
        self.opened: Documents = {}
        self.folders: set[Path] = set()
        self.initialized = False
        self.hierarchical = False
        self.features = FEATURES
        self.versioned_edits = False
        self.lint_mode = "off"
        self.shutdown = False
        self.diagnostics = Diagnostics(self.publish)

    def send(self, **message):
        data = json.dumps({"jsonrpc": "2.0", **message}, separators=(",", ":")).encode()
        with self.lock:
            self.output.write(f"Content-Length: {len(data)}\r\n\r\n".encode() + data)
            self.output.flush()

    def publish(self, params):
        self.send(method="textDocument/publishDiagnostics", params=params)

    def sync(self, action: str, params: dict):
        item = params["textDocument"]
        uri = item["uri"]
        path = file_path(uri)
        if action == "didClose":
            self.opened.pop(path, None)
        elif action in ("didOpen", "didChange"):
            version = item["version"]
            if type(version) is not int:
                raise ValueError("Invalid document version")
            if action == "didOpen":
                self.opened[path] = Document(uri, item["text"], version)
            else:
                doc = self.opened[path]
                if version <= doc.version:
                    return
                self.opened[path] = doc.changed(params["contentChanges"], version)
        elif action == "didSave" and "text" in params:
            self.opened[path] = Document(uri, params["text"], self.opened[path].version)
        self.diagnostics.refresh(self.opened, self.lint_mode)

    def configure(self, options):
        mode = options.get("lint") if isinstance(options, dict) else None
        if mode in ("off", "on", "unused") and mode != self.lint_mode:
            self.lint_mode = mode
            if self.opened:
                self.diagnostics.refresh(self.opened, mode)

    def dispatch(self, method: str, params, notification: bool):
        if self.shutdown:
            raise RpcError(-32600, "Server has shut down")
        if not self.initialized and method != "initialize":
            raise RpcError(-32002, "Server not initialized")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise RpcError(-32602, "Expected named parameters")
        namespace, _, action = method.partition("/")
        if notification:
            if namespace == "textDocument" and action in ("didOpen", "didChange", "didSave", "didClose"):
                self.sync(action, params)
            elif method == "workspace/didChangeWatchedFiles":
                self.diagnostics.refresh(self.opened, self.lint_mode)
            elif method == "workspace/didChangeConfiguration":
                settings = params.get("settings")
                if isinstance(settings, dict):
                    self.configure(settings.get("gordan"))
            elif method == "workspace/didChangeWorkspaceFolders":
                event = params["event"]
                removed, added = local_folders(event["removed"]), local_folders(event["added"])
                self.folders = (self.folders - removed) | added
            return
        if method == "initialize":
            if self.initialized:
                raise RpcError(-32600, "Server already initialized")
            client = params.get("capabilities", {})
            capabilities = client.get("textDocument", {})
            providers = CAPABILITIES
            if "codeActionLiteralSupport" in capabilities.get("codeAction", {}):
                self.features = FEATURES | {"codeAction"}
                providers = CAPABILITIES | {"codeActionProvider": {"codeActionKinds": ["quickfix"]}}
                edits = client.get("workspace", {}).get("workspaceEdit", {})
                self.versioned_edits = edits.get("documentChanges", False)
            symbols = capabilities.get("documentSymbol", {})
            self.hierarchical = symbols.get("hierarchicalDocumentSymbolSupport", False)
            folders = params.get("workspaceFolders")
            if folders is None and params.get("rootUri"):
                folders = [{"uri": params["rootUri"]}]
            self.folders = local_folders(folders or [])
            self.configure(params.get("initializationOptions"))
            self.initialized = True
            return {"capabilities": providers, "serverInfo": {"name": "Gordan"}}
        if method == "shutdown":
            self.shutdown = True
            self.diagnostics.stop()
            return None
        if method == "workspace/symbol":
            return workspace_symbols(params["query"], self.folders, self.opened)
        if namespace == "callHierarchy" and action in ("incomingCalls", "outgoingCalls"):
            return call_hierarchy(action, params["item"], self.opened, self.folders)
        if namespace == "textDocument" and action in self.features:
            path = file_path(params["textDocument"]["uri"])
            if path not in self.opened:
                raise RpcError(-32602, "Document is not open")
            if action == "codeAction":
                return code_actions(path, self.opened, params, self.versioned_edits)
            return feature(action, params, path, self.opened, self.hierarchical, self.folders)
        raise RpcError(-32601, f"Method not found: {method}")

    def serve(self, stream) -> int:
        try:
            while True:
                request_id = None
                notification = False
                try:
                    message = read_message(stream)
                    if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0"
                            or not isinstance(message.get("method"), str)
                            or "id" in message and type(message["id"]) not in (str, int)):
                        raise RpcError(-32600, "Invalid request")
                    request_id = message.get("id")
                    notification = "id" not in message
                    method = message["method"]
                    if notification and method == "exit":
                        return 0 if self.shutdown else 1
                    result = self.dispatch(method, message.get("params"), notification)
                    if not notification:
                        self.send(id=request_id, result=result)
                    continue
                except EOFError:
                    return 0
                except RpcError as exc:
                    error = {"code": exc.code, "message": str(exc)}
                except (KeyError, ValueError, TypeError, AttributeError, IndexError) as exc:
                    error = {"code": -32602, "message": f"Invalid parameters: {exc}"}
                except Exception:
                    logging.getLogger(__name__).exception("Gordan LSP request failed")
                    error = {"code": -32603, "message": "Internal error"}
                if not notification:
                    self.send(id=request_id, error=error)
        finally:
            self.diagnostics.stop()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="gordan lsp", description="Run the Gordan language server on stdio.")
    parser.add_argument("--stdio", action="store_true", help="use standard streams (default)")
    parser.parse_args(argv)
    try:
        return Server(sys.stdout.buffer).serve(sys.stdin.buffer)
    except BrokenPipeError:
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
