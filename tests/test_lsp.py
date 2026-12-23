#!/usr/bin/env python3
"""kat_lsp tests: drive the server over stdio with Content-Length
framed JSON-RPC, exactly as an editor would. Diagnostics must come
from the real katc check --json machinery (bad program -> pointed
diagnostic, fixed buffer -> cleared), completion must offer keywords,
camelCase builtins and Option/Result methods after a dot, and
shutdown/exit must end the process cleanly."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LSP = [sys.executable, os.path.join(ROOT, "kat_lsp.py")]

BAD = '#strict\nfn main() {\n    val x: i64 = "nope"\n    println(x)\n}\n'
GOOD = '#strict\nfn main() {\n    val x: i64 = 41\n    println(x + 1)\n}\n'


class LspClient:
    def __init__(self):
        self.proc = subprocess.Popen(
            LSP, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE)
        self.next_id = 0
        self.notifications = []

    def send(self, method, params=None, is_request=False):
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if is_request:
            self.next_id += 1
            msg["id"] = self.next_id
        body = json.dumps(msg).encode("utf-8")
        self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body))
        self.proc.stdin.write(body)
        self.proc.stdin.flush()
        return msg.get("id")

    def read_one(self):
        headers = {}
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise AssertionError(
                    "kat_lsp closed stdout; stderr: "
                    + self.proc.stderr.read().decode("utf-8", "replace"))
            line = line.strip()
            if not line:
                break
            name, value = line.split(b":", 1)
            headers[name.strip().lower()] = value.strip()
        length = int(headers[b"content-length"])
        return json.loads(self.proc.stdout.read(length).decode("utf-8"))

    def request(self, method, params=None):
        req_id = self.send(method, params, is_request=True)
        while True:
            msg = self.read_one()
            if msg.get("id") == req_id:
                return msg
            self.notifications.append(msg)

    def wait_notification(self, method):
        for i, msg in enumerate(self.notifications):
            if msg.get("method") == method:
                return self.notifications.pop(i)
        while True:
            msg = self.read_one()
            if msg.get("method") == method:
                return msg
            self.notifications.append(msg)

    def diagnostics(self):
        msg = self.wait_notification("textDocument/publishDiagnostics")
        return msg["params"]["diagnostics"]

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()
        for stream in (self.proc.stdin, self.proc.stdout,
                       self.proc.stderr):
            try:
                stream.close()
            except OSError:
                pass


class KatLsp(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.td.name, "main.kat")
        self.uri = "file://" + self.path
        self.client = LspClient()
        resp = self.client.request("initialize", {
            "processId": None, "rootUri": "file://" + self.td.name,
            "capabilities": {}})
        self.assertIn("result", resp)
        self.caps = resp["result"]["capabilities"]
        self.client.send("initialized", {})

    def tearDown(self):
        self.client.close()
        self.td.cleanup()

    def open_doc(self, text):
        self.client.send("textDocument/didOpen", {"textDocument": {
            "uri": self.uri, "languageId": "kat", "version": 1,
            "text": text}})
        return self.client.diagnostics()

    def test_capabilities(self):
        self.assertTrue(self.caps["hoverProvider"])
        self.assertEqual(
            self.caps["completionProvider"]["triggerCharacters"], ["."])
        self.assertEqual(self.caps["textDocumentSync"]["change"], 1)

    def test_diagnostics_for_bad_program_then_cleared_on_change(self):
        diags = self.open_doc(BAD)
        self.assertEqual(len(diags), 1, diags)
        d = diags[0]
        self.assertEqual(d["severity"], 1)
        self.assertEqual(d["code"], "E_TYPE")
        self.assertEqual(d["source"], "katc")
        self.assertIn("declared i64 but given str", d["message"])
        self.assertIn("hint:", d["message"])
        # "nope" literal: line 3 (0-based 2), columns 18..24 (1-based)
        self.assertEqual(d["range"]["start"],
                         {"line": 2, "character": 17})
        self.assertEqual(d["range"]["end"],
                         {"line": 2, "character": 23})
        # No temp file is left beside the original.
        self.assertEqual(os.listdir(self.td.name), [])

        self.client.send("textDocument/didChange", {
            "textDocument": {"uri": self.uri, "version": 2},
            "contentChanges": [{"text": GOOD}]})
        self.assertEqual(self.client.diagnostics(), [])

        # didSave re-checks; didClose clears.
        self.client.send("textDocument/didSave", {
            "textDocument": {"uri": self.uri}, "text": BAD})
        self.assertEqual(len(self.client.diagnostics()), 1)
        self.client.send("textDocument/didClose",
                         {"textDocument": {"uri": self.uri}})
        self.assertEqual(self.client.diagnostics(), [])

    def test_hover_keyword_builtin_and_directive(self):
        self.open_doc('#strict\nfn main() { println(readFile("x")) }\n')
        # position inside "println" (line 1, char 14)
        resp = self.client.request("textDocument/hover", {
            "textDocument": {"uri": self.uri},
            "position": {"line": 1, "character": 14}})
        self.assertIn("println", resp["result"]["contents"]["value"])
        # inside "#strict"
        resp = self.client.request("textDocument/hover", {
            "textDocument": {"uri": self.uri},
            "position": {"line": 0, "character": 3}})
        self.assertIn("borrow", resp["result"]["contents"]["value"])
        # inside "fn"
        resp = self.client.request("textDocument/hover", {
            "textDocument": {"uri": self.uri},
            "position": {"line": 1, "character": 1}})
        self.assertIn("function", resp["result"]["contents"]["value"])

    def test_completion_keywords_and_camelcase_builtins(self):
        self.open_doc('#strict\nfn main() {\n    \n}\n')
        resp = self.client.request("textDocument/completion", {
            "textDocument": {"uri": self.uri},
            "position": {"line": 2, "character": 4}})
        labels = {i["label"] for i in resp["result"]["items"]}
        for want in ("fn", "val", "var", "match", "defer",
                     "println", "readFile", "sleepMs", "tcpConnect",
                     "Option", "Result", "Some", "Ok"):
            self.assertIn(want, labels)
        # snake_case spellings are never suggested
        self.assertNotIn("read_file", labels)
        self.assertNotIn("sleep_ms", labels)

    def test_completion_methods_after_dot(self):
        src = ('#strict\nfn f() -> Option<i64> { return Some(1) }\n'
               'fn main() { println(f().un) }\n')
        self.open_doc(src)
        line = src.split("\n")[2]
        resp = self.client.request("textDocument/completion", {
            "textDocument": {"uri": self.uri},
            "position": {"line": 2,
                         "character": line.index("un") + 2}})
        items = resp["result"]["items"]
        labels = {i["label"] for i in items}
        self.assertIn("unwrapOr", labels)
        self.assertIn("unwrap", labels)
        details = " ".join(i["detail"] for i in items)
        self.assertIn("Option.unwrapOr", details)
        # keywords do not leak into method completion
        self.assertNotIn("fn", labels)

    def test_shutdown_exit_clean(self):
        resp = self.client.request("shutdown")
        self.assertIsNone(resp["result"])
        self.client.send("exit")
        self.assertEqual(self.client.proc.wait(timeout=10), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
