"""kb.mcp_server 的协议边界：坏消息不能把 server 打死（回归：曾对 list 直接 .get 崩溃）。"""

import unittest

from kb import mcp_server


class HandleTest(unittest.TestCase):
    def test_list_message_returns_jsonrpc_error(self) -> None:
        out = mcp_server.handle([])  # type: ignore[arg-type]
        assert out is not None
        self.assertEqual(out["error"]["code"], -32600)
        self.assertIn("对象", out["error"]["message"])

    def test_scalar_message_returns_jsonrpc_error(self) -> None:
        out = mcp_server.handle(1)  # type: ignore[arg-type]
        assert out is not None
        self.assertEqual(out["error"]["code"], -32600)

    def test_tools_list(self) -> None:
        out = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert out is not None
        names = {t["name"] for t in out["result"]["tools"]}
        self.assertEqual(names, {"ask_vault", "search_vault", "lint_vault"})

    def test_unknown_method(self) -> None:
        out = mcp_server.handle({"jsonrpc": "2.0", "id": 2, "method": "no/such"})
        assert out is not None
        self.assertEqual(out["error"]["code"], -32601)

    def test_bad_params_shape(self) -> None:
        out = mcp_server.handle(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": []}
        )
        assert out is not None
        self.assertIn("error", out)

    def test_notification_gets_no_reply(self) -> None:
        self.assertIsNone(
            mcp_server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
        )

    def test_initialize(self) -> None:
        out = mcp_server.handle({"jsonrpc": "2.0", "id": 4, "method": "initialize"})
        assert out is not None
        self.assertEqual(out["result"]["serverInfo"]["name"], "kb-agent")


if __name__ == "__main__":
    unittest.main()
