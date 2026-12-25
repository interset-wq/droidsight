import json
import subprocess
import sys
import unittest


class McpTest(unittest.TestCase):
    def test_initialize_and_tools_list_over_stdio(self):
        requests = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "ping", "params": {}},
        ]
        payload = "\n".join(json.dumps(item) for item in requests) + "\n"
        proc = subprocess.run(
            [sys.executable, "-m", "droidsight", "mcp"],
            input=payload,
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        by_id = {item["id"]: item for item in responses if "id" in item}
        self.assertEqual(set(by_id), {1, 2, 3})
        self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], "droidsight")
        tools = by_id[2]["result"]["tools"]
        names = {tool["name"] for tool in tools}
        self.assertIn("android_snapshot", names)
        self.assertIn("android_tap", names)
        self.assertIn("android_audit", names)
        self.assertIn("android_events", names)
        self.assertIn("android_skip_ad", names)
        self.assertIn("android_wait", names)
        self.assertEqual(by_id[3]["result"], {})


if __name__ == "__main__":
    unittest.main()
