from . import generic

GUIDE = """Use official MCP v1 SDK and stdio. Entry point server.py or server.ts compiled to dist/server.js. Describe install and client config in README. Include tools, resources and prompts as requested. For each tool QA supplies tests/cases.json mapping tool name to {"valid":object,"invalid":object}. Valid must succeed, invalid must produce a protocol or tool error. Each MCP task owns distinct tools or shared interfaces; place cases only for tools tested by that task."""


def scaffold(kind):
    if kind == "mcp-python":
        return {
            "requirements.txt": "mcp>=1.12,<2\n",
            "server.py": 'from mcp.server.fastmcp import FastMCP\n\nmcp = FastMCP("Factory")\n\nif __name__ == "__main__":\n    mcp.run()\n',
        }
    return {
        "package.json": '{"type":"module","scripts":{"build":"tsc","start":"node dist/server.js"},"dependencies":{"@modelcontextprotocol/sdk":"^1","zod":"^3"},"devDependencies":{"typescript":"^5","@types/node":"^18"}}',
        "tsconfig.json": '{"compilerOptions":{"target":"ES2022","module":"NodeNext","moduleResolution":"NodeNext","outDir":"dist","strict":true,"skipLibCheck":true},"include":["*.ts"]}',
        "server.ts": 'import {McpServer} from "@modelcontextprotocol/sdk/server/mcp.js";\nimport {StdioServerTransport} from "@modelcontextprotocol/sdk/server/stdio.js";\nconst server = new McpServer({name:"factory",version:"1.0.0"});\nawait server.connect(new StdioServerTransport());\n',
    }


def checks(kind, root, final):
    cmds = generic.checks(kind, root, final)
    if final:
        cmds.append(["python", "/source/_factory_mcp.py", kind])
    return cmds
