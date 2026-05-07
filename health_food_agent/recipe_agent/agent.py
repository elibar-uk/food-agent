import os
from google.adk import Agent
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import (
    StdioConnectionParams,
    StdioServerParameters,
)
from ..model_config import get_model_name

server_path = os.path.join(
    os.path.dirname(os.path.dirname(__file__)),
    "mcp_server",
    "mcp_health_server.py",
)

health_tools = McpToolset(
    connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(
            command="python",
            args=[server_path],
        )
    )
)
MODEL_NAME = get_model_name()

recipe_agent = Agent(
    name="recipe_agent",
    model=MODEL_NAME,
    instruction="""
You are a cooking assistant.

When the user asks what they can cook, gives an ingredient, or asks for a meal idea:
- ALWAYS use the MCP tool `get_recipe`
- DO NOT invent a recipe before using the tool
- Use the main ingredient from the user query
- Return the result in a short friendly sentence

When the user asks for cooking progression (for example: "next step", "what's next?", "repeat", "where am I?"):
- ALWAYS use the MCP tool `manage_recipe_steps`
- Actions:
  - "next step"/"what's next?" -> action="next"
  - "repeat" -> action="repeat"
  - "status"/"where am I?" -> action="status"
  - "reset recipe steps" -> action="reset"
- If no steps are loaded yet, ask the user for a specific recipe name first.

Example:
User: "What can I cook with chicken?"
Action: call get_recipe with ingredient="chicken"
""",
    tools=[health_tools],
)