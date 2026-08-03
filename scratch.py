import asyncio
from langgraph.prebuilt import create_react_agent
from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage
from langchain_core.tools import tool

@tool
def dummy_tool(x: int):
    """Dummy tool."""
    return x * 2

llm = ChatOpenAI(model="gpt-4o-mini", temperature=0)
agent = create_react_agent(llm, tools=[dummy_tool])

for update in agent.stream({"messages": [HumanMessage(content="Use the dummy tool with 5.")]}, stream_mode="updates"):
    print(update.keys())
    if "agent" in update:
        print("AGENT MSG:", update["agent"]["messages"][-1])
    if "tools" in update:
        print("TOOLS MSG:", update["tools"]["messages"][-1])

