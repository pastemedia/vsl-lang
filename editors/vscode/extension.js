const vscode = require("vscode");
const { LanguageClient, TransportKind } = require("vscode-languageclient/node");

let client;

function activate(context) {
  const configured = vscode.workspace.getConfiguration("vsl").get("pythonPath");
  const defaultPy = process.platform === "win32" ? "python" : "python3";
  const serverOptions = {
    command: configured && configured.trim() ? configured.trim() : defaultPy,
    args: ["-m", "vsl", "lsp"],
    transport: TransportKind.stdio,
  };
  const clientOptions = {
    documentSelector: [{ scheme: "file", language: "vsl" }],
  };
  client = new LanguageClient("vslLsp", "VSL Language Server", serverOptions, clientOptions);
  client.start();
  context.subscriptions.push(client);
}

function deactivate() {
  return client ? client.stop() : undefined;
}

module.exports = { activate, deactivate };
