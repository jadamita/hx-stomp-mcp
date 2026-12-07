"""Exercise the actual MCP stdio handshake and tools without pedal writes."""
import asyncio
import sys
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    params = StdioServerParameters(command=sys.executable, args=[str(Path(__file__).with_name('server.py'))])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print('Tools:', ', '.join(t.name for t in tools.tools))
            for name, args in [('capabilities', {}), ('search_models', {'query':'Ducked Delay'}),
                               ('select_snapshot', {'port':'DRY RUN', 'snapshot':3}), ('list_midi_ports', {})]:
                result = await session.call_tool(name, args)
                assert not result.isError, result
                print(name, result.structuredContent or result.content)


if __name__ == '__main__':
    asyncio.run(main())
