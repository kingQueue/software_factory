import asyncio
import json
import sys
from pathlib import Path
from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError


async def probe():
    cases = {}
    for path in Path("tests").rglob("cases.json"):
        cases.update(json.loads(path.read_text()))
    py = sys.argv[1] == "mcp-python"
    params = StdioServerParameters(
        command="python" if py else "node",
        args=["server.py" if py else "dist/server.js"],
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        tools = []
        cursor = None
        while True:
            page = await client.list_tools(cursor=cursor)
            tools.extend(page.tools)
            cursor = page.nextCursor
            if not cursor:
                break
        assert set(cases) == {t.name for t in tools}, (
            "Tool fixtures must cover exactly the advertised tools"
        )
        for tool in tools:
            validator = Draft202012Validator(tool.inputSchema)
            case = cases[tool.name]
            validator.validate(case["valid"])
            assert not (await client.call_tool(tool.name, case["valid"])).isError, (
                tool.name
            )
            try:
                bad = await client.call_tool(tool.name, case["invalid"])
            except McpError:
                continue
            assert bad.isError, f"{tool.name} accepted invalid input"


asyncio.run(probe())
