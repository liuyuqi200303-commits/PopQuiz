"""独立客户端启动 stdio 子进程，仅使用临时测试笔记。"""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from backend.app.db.notes import NoteStore
from backend.app.services.notes import import_note


class NotesMcpTest(IsolatedAsyncioTestCase):
    async def test_stdio_search(self):
        with TemporaryDirectory() as folder:
            db = Path(folder) / "notes.sqlite3"
            server = StdioServerParameters(
                command=sys.executable,
                args=["-c", "from backend.mcp_server import asyncio, serve, Path; "
                      f"asyncio.run(serve(Path({str(db)!r})))"],
                cwd=Path(__file__).resolve().parents[2],
                env={"TMP": folder, "TEMP": folder, "PYTHONUTF8": "1"},
            )
            async with stdio_client(server) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tool, = (await client.list_tools()).tools
                self.assertEqual(tool.name, "search_notes")
                self.assertTrue(tool.annotations.readOnlyHint)
                args = {"query": "向量时钟", "limit": 1}
                empty = await client.call_tool(tool.name, args)
                self.assertEqual(empty.structuredContent, {"results": []})
                self.assertFalse(db.exists())

                store = NoteStore(db)
                import_note(store, "分布式.md", "# 时间\n向量时钟用于判断事件的因果关系。")
                import_note(store, "缓存.txt", "缓存淘汰策略包括 LRU。")
                before = db.read_bytes()
                result = await client.call_tool(tool.name, args)
                self.assertFalse(result.isError)
                hit, = result.structuredContent["results"]
                self.assertIn("分布式.md", hit["citation"])
                self.assertIn("因果关系", hit["text"])
                miss = await client.call_tool(tool.name, {"query": "photosynthesis"})
                self.assertEqual(miss.structuredContent, {"results": []})
                for invalid in ({"query": " "}, {"query": "a" * 121}, {**args, "limit": 5},
                                {**args, "path": "other.db"}, {**args, "account": "alice"}):
                    self.assertTrue((await client.call_tool(tool.name, invalid)).isError)
                self.assertTrue((await client.call_tool("delete_note", args)).isError)
                self.assertEqual(db.read_bytes(), before)
