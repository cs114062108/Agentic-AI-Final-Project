from __future__ import annotations

import os
from typing import Callable, Coroutine, TYPE_CHECKING, Any, TypeAlias
import asyncio
from collections import defaultdict

import json
from src.utils import Logger, RESULTS_DIR
from src.utils.definition import ToolType
from src.utils.tool_utils import generate_schema

from src.extension import ExtensionEngine, ToolCog, Tool

from openai.types.chat import ChatCompletionToolUnionParam

class Toolbox(ExtensionEngine[ToolType]):
    # -- Tools --
    initial_extensions: list[str]
    
    def __init__(self, tools: list[ToolType] = []):
        super().__init__()
        
        self.tools = tools
        self.tool_names = []
        self.tool_schemas = []
        
        # -- Tools --
        self.initial_extensions = []
        for filename in os.listdir("./src/tools"):
            if filename.endswith(".py"):
                self.initial_extensions.append("src.tools." + filename[:-3])
        Logger.info(f"Toolbox initial_extensions = {self.initial_extensions}")
        
        Logger.info(f"Loading {len(self.initial_extensions)} tool files")
        count = 0
        for extension in self.initial_extensions:
            try:
                Logger.info(f"Loading tool extention: {extension}")
                self.load_extension(extension)
                count += 1
            except Exception as err:
                Logger.warning(f"Error loading '{extension}' tool: {err}")
        Logger.info(f"Loaded {count}/{len(self.initial_extensions)} tool files")
        Logger.info(f"Found {len(self.tools)} tools: {list(self.tools_dict.keys())}")

    def _resolve_prefills(self, tool: Tool[ToolType], prefills: dict[str, object]) -> dict[str, object]:
        """Extract required prefill arguments for a specific tool."""
        fills: dict[str, object] = {}
        if tool.has_prefills() and tool.prefills_list:
            for arg_name in tool.prefills_list:
                arg_object = prefills.get(arg_name)
                if arg_object is None:
                    raise ValueError(f"script-prefilled object '{arg_name}' not satisfied")
                fills[arg_name] = arg_object
        return fills

    # --- Snapshot & Restore Management ---
    def take_snapshots(self, prefills: dict[str, object] | None = None) -> dict[str, Any]:
        """Take state snapshots for all tools that register a snapshotter & restorer."""
        prefills = prefills or {}
        snapshots: dict[str, Any] = {}
        
        for name, tool in self.tools_dict.items():
            if isinstance(tool, Tool) and tool.has_restorer():
                try:
                    fills = self._resolve_prefills(tool, prefills)
                    snapshots[name] = tool.take_snapshot(**fills)
                except Exception as err:
                    Logger.warning(f"[Toolbox Snapshot] Failed taking snapshot for '{name}': {err}")
        return snapshots

    def restore_snapshots(self, snapshots: dict[str, object], prefills: dict[str, object] | None = None):
        """Restore states from snapshots for all recorded tools."""
        prefills = prefills or {}
        
        for name, snapshot in snapshots.items():
            tool = self.tools_dict.get(name)
            if isinstance(tool, Tool) and tool.has_restorer():
                try:
                    fills = self._resolve_prefills(tool, prefills)
                    tool.restore(snapshot, **fills)
                    Logger.info(f"[Toolbox Restore] Successfully restored state for tool '{name}'")
                except Exception as err:
                    Logger.warning(f"[Toolbox Restore] Failed restoring state for '{name}': {err}")
    
    # --- Process Tools ---
    def process_tool(
        self, name: str, args_text: str, 
        prefills: dict[str, object] | None = None,
        additional_tools: dict[str, ToolType] | None = None
    ) -> tuple[bool, str]:
        """Processes registered tools and additional tools

        Args:
            name (str): The name of the tool
            args_text (str): The jsonfied arguments text
            additional_tools (dict[str, ToolType]): Additional Tools

        Returns:
            succeeded (bool): Succeeded or not
            result (str): The result
        """
        succeeded = False
        result = ""
        prefills = prefills or {}
        additional_tools = additional_tools or {}
        
        try:
            args: dict[str, object] = json.loads(args_text)
            if not isinstance(args, dict):
                raise ValueError("arguments must be a JSON object")
        except (json.JSONDecodeError, ValueError) as jerr:
            Logger.warning(f"[Tool Arguments] Invalid arguments")
            Logger.warning(f"{jerr.__class__.__name__}: {jerr}")
            result = f"The arguments provided are invalid"
            return (succeeded, result)
        
        tool = self.tools_dict.get(name)
        if (not tool) and (additional_tools != {}):
            tool = additional_tools.get(name)
            if tool:
                Logger.info(f"[Addition Tool] Will try process additional tool '{name}'")
        
        if tool:
            Logger.info(f"[Tool] Processing tool '{name}'...")
            Logger.info(f"[Tool] {args_text}")
            try:
                if isinstance(tool, Tool) and tool.has_prefills():
                    try:
                        fills = self._resolve_prefills(tool, prefills)
                    except ValueError as verr:
                        result = f"Sorry, {verr}"
                        Logger.warning(f"[Tool Prefill] Tool '{name}': {result}")
                        return (succeeded, result)
                    
                    Logger.info(f"[Tool Prefill] Tool '{name}' prefills satisfied: {fills}")
                    result = tool(**fills, **args)
                else:
                    result = tool(**args)
                Logger.info(f"[Tool] Tool '{name}' execution completed")
                succeeded = True
                return (succeeded, result)
            except Exception as err:
                Logger.warning(f"[Tool Failed] Error processing tool '{name}'")
                Logger.warning(f"{err.__class__.__name__}: {err}")
                result = f"The tool '{name}' has failed when executing with unprovided reasons"
                return (succeeded, result)

        Logger.warning(f"[No Tool] Tool named '{name}' not found")
        result = f"The tool '{name}' is not available or not found"
        return (succeeded, result)
    
    # Just leave it, won't be used now
    async def process_tool_async(self, name: str, args: dict[str, object]) -> str:
        func = self.tools_dict.get(name)
        if func:
            if isinstance(func, Coroutine):
                Logger.info(f"Processing CORO tool '{name}'")
                return await func(**args)
            else:
                Logger.info(f"Processing tool '{name}'")
                return func(**args)
        Logger.warning(f"Tool named '{name}' not found")
        return f"Sorry, tool '{name}' not available or not found"
    
    # --- Dump and Save Schemas ---
    def get_prefills(self) -> dict[str, list[str] | None]:
        tools_prefills: dict[str, list[str] | None] = {}
        for tool_name, tool in self.tools_dict.items():
            tools_prefills[tool_name] = tool.prefills_list
        return tools_prefills
    
    def save_tool_schemas(self):
        json_path = RESULTS_DIR / "tool_schemas.json"
        
        dat: dict[str, object] = {}
        dat["schemas"] = self.tool_schemas
        dat["prefills"] = self.get_prefills()
        
        with json_path.open("w", encoding="utf-8") as file:
            json.dump(dat, file, indent=2, ensure_ascii=False)




if __name__ == "__main__":
    tools_init = []
    TestToolbox = Toolbox(tools=tools_init)
    
    print()
    print("----- Test -----")
    print(f"cog_names: {TestToolbox.cog_names}")
    print(f"tools: {TestToolbox.tools}")
    print(f"tool_names: {TestToolbox.tool_names}")
    print(f"tools_dict: {TestToolbox.tools_dict}")
    
    #print(f"tool_schemas: {TestToolbox.tool_schemas}")
    #tool_schemas_text = json.dumps(TestToolbox.tool_schemas, indent=2, ensure_ascii=False)
    #print(tool_schemas_text)
    
    print()
    print("tool_prefills:")
    tools_prefills = TestToolbox.get_prefills()
    tools_prefills_text = json.dumps(tools_prefills, indent=2, ensure_ascii=False)
    print(tools_prefills_text)
    
    TestToolbox.save_tool_schemas()
