"""Run inside the image, without a network."""

import base64
import json
import threading
import unittest
import urllib.request
from http.server import HTTPServer

import server


def ask(name, text, seconds=5, **files):
    files = {name: text, **{k.replace("_", "."): v for k, v in files.items()}}
    body = {k: base64.b64encode(v.encode()).decode() for k, v in files.items()}
    return server.run({"file": name, "files": body}, seconds)


class RunTests(unittest.TestCase):
    def test_python_and_node_read_the_other_files(self):
        result = ask("a.py", "print(open('d.csv').read())", d_csv="جدول")
        self.assertEqual(result, {"code": 0, "late": False, "out": "جدول\n"})
        result = ask("a.js", "console.log(require('./b.js').x)", b_js="exports.x=7")
        self.assertEqual((result["code"], result["out"]), (0, "7\n"))

    def test_a_failing_test_is_told(self):
        text = "import unittest\nclass T(unittest.TestCase):\n def test(self): self.assertEqual(1,2)\nunittest.main()"
        result = ask("test_a.py", text)
        self.assertEqual(result["code"], 1)
        self.assertIn("1 != 2", result["out"])

    def test_limits(self):
        self.assertTrue(ask("a.py", "while True: pass", 1)["late"])
        result = ask("a.py", "print('a'*99999); raise SystemExit('the end')")
        self.assertLess(len(result["out"]), 6100)
        self.assertIn("the end", result["out"])
        big = "open('x','wb').write(b'0'*20_000_000)"
        self.assertNotEqual(ask("a.py", big)["code"], 0)

    def test_there_is_no_network(self):
        text = "import socket\nsocket.create_connection(('1.1.1.1',443),2)"
        self.assertNotEqual(ask("a.py", text)["code"], 0)

    def test_refused(self):
        for name in ("a.sh", "../a.py", "/a.py"):
            with self.assertRaises((ValueError, KeyError)):
                ask(name, "1")
        with self.assertRaises(ValueError):
            server.run({"file": "a.py", "files": {}})

    def test_it_answers_once(self):
        http = HTTPServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=http.handle_request)
        thread.start()
        url = f"http://127.0.0.1:{http.server_port}/run"
        with urllib.request.urlopen(url, b"[]", 5) as response:
            self.assertEqual(json.load(response), {"error": "invalid_request"})
        thread.join(5)
        self.assertFalse(thread.is_alive())
        http.server_close()


if __name__ == "__main__":
    unittest.main()
