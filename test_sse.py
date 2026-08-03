import asyncio
from langchain_mcp_adapters.client import MultiServerMCPClient

async def test():
    config = {
        "transport": "sse",
        "url": "https://expense-tracker-mcp-z53n.onrender.com/sse",
    }
    client = MultiServerMCPClient({"test_server": config})
    try:
        tools = await client.get_tools()
        print("Success! Tools:", tools)
    except Exception as e:
        print("Error during get_tools:", type(e), e)

asyncio.run(test())
