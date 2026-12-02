import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ContractTest(unittest.TestCase):
    def test_tools_json_shape(self):
        data = json.loads((ROOT / "tools.json").read_text(encoding="utf-8"))
        self.assertIn("graph", data)
        self.assertIn("memory", data)
        graph = {tool["name"] for tool in data["graph"]}
        memory = {tool["name"] for tool in data["memory"]}
        self.assertTrue({"query_graph", "get_node", "kn_affected"} & graph or {"query_graph", "get_node"} <= graph)
        self.assertIn("recall_project", memory)
        self.assertIn("pack", memory)

    def test_docs_example_is_valid(self):
        data = json.loads((ROOT / "docs.json.example").read_text(encoding="utf-8"))
        for key in ("db", "embedding", "chunk", "roots"):
            self.assertIn(key, data)
        self.assertTrue(data["roots"])
        self.assertTrue(all("sensitivity" in root for root in data["roots"]))

    def test_python_sources_compile(self):
        for name in ("kn_mcp.py", "docs_index.py"):
            source = (ROOT / name).read_text(encoding="utf-8")
            compile(source, name, "exec")

    def test_cli_help(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "kn"), "--help"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for command in ("mcp", "install", "doctor", "docs"):
            self.assertIn(command, proc.stdout)

    def test_agent_contract_exists(self):
        text = (ROOT / "KNOWLEDGE_NAVIGATION.md").read_text(encoding="utf-8")
        self.assertIn("knowledge-navigation", text)
        self.assertIn("kn", text)


if __name__ == "__main__":
    unittest.main()
