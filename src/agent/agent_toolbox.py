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
from src.life_store import LifeError, tool_actor_context

from openai.types.chat import ChatCompletionToolUnionParam

# (tool_name, snapshot_object, merged_call_context)
UndoRecord: TypeAlias = tuple[str, object, dict[str, object]]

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
        failures = []
        for extension in self.initial_extensions:
            try:
                Logger.info(f"Loading tool extention: {extension}")
                self.load_extension(extension)
                count += 1
            except Exception as err:
                failures.append(extension)
                Logger.warning(f"Error loading '{extension}' tool: {err}")
        Logger.info(f"Loaded {count}/{len(self.initial_extensions)} tool files")
        if failures:
            raise RuntimeError('工具模組未完整載入，取消啟動：' + ', '.join(failures))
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
    def take_snapshots(self, prefills: dict[str, object] | None = None) -> dict[str, object]:
        """Take state snapshots for all tools that register a snapshotter & restorer."""
        prefills = prefills or {}
        snapshots: dict[str, object] = {}
        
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
    
    # --- Rollback Management (LIFO) ---
    def rollback(self, undo_stack: list[UndoRecord]):
        """Restore tool states in reverse chronological order (LIFO)."""
        while undo_stack:
            name, snapshot, call_context = undo_stack.pop()
            tool = self.tools_dict.get(name)
            if isinstance(tool, Tool) and tool.has_restorer():
                try:
                    tool.restore(snapshot, call_context)
                    Logger.info(f"[Toolbox Rollback] Successfully restored state for tool '{name}'")
                except Exception as err:
                    Logger.warning(f"[Toolbox Rollback] Failed restoring state for '{name}': {err}")
    
    # --- Process Tools ---
    def process_tool(
        self, name: str, args_text: str, 
        prefills: dict[str, object] | None = None,
        additional_tools: dict[str, ToolType] | None = None,
        undo_stack: list[UndoRecord] | None = None
    ) -> tuple[bool, str]:
        """Processes registered tools and captures pre-execution snapshots if undo_stack is provided.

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
                fills: dict[str, object] = {}
                if isinstance(tool, Tool) and tool.has_prefills():
                    try:
                        fills = self._resolve_prefills(tool, prefills)
                    except ValueError as verr:
                        result = f"Sorry, {verr}"
                        Logger.warning(f"[Tool Prefill] Tool '{name}': {result}")
                        return (succeeded, result)
                    
                    Logger.info(f"[Tool Prefill] Tool '{name}' prefills satisfied: {fills}")
                
                # Capture snapshot right before execution using merged context (args + prefills)
                if isinstance(tool, Tool) and tool.has_restorer() and undo_stack is not None:
                    call_context: dict[str, object] = {**args, **fills}
                    try:
                        snapshot = tool.take_snapshot(call_context)
                        undo_stack.append((name, snapshot, call_context))
                    except Exception as snap_err:
                        Logger.warning(f"[Toolbox Snapshot] Failed taking snapshot for '{name}': {snap_err}")

                from src.core.services import family_manager
                actor = prefills.get('user_id')
                allow_household = bool(prefills.get('allow_household', True))
                family = family_manager.life_store.family_snapshot()
                if allow_household and family is not None and not family['members'].get(str(actor), {}).get('active', False):
                    raise LifeError('僅有效的家庭成員可以使用工具。')
                if allow_household and prefills.get('confirm_writes'):
                    from src.agent.action_drafts import prepare
                    draft_result = prepare(family_manager.life_store, actor, name, args, prefills)
                    if draft_result is not None:
                        return True, draft_result
                # The SQLite transaction checks this actor again, covering removal
                # while an LLM request or tool operation was waiting in flight.
                with tool_actor_context(actor):
                    result = tool(**fills, **args) if fills else tool(**args)
                Logger.info(f"[Tool] Tool '{name}' execution completed")
                succeeded = True
                return (succeeded, result)
            except Exception as err:
                Logger.warning(f"[Tool Failed] Error processing tool '{name}'")
                Logger.warning(f"{err.__class__.__name__}: {err}")
                if isinstance(err, (LifeError, ValueError, TypeError)):
                    result = json.dumps({'ok': False, 'error': str(err)}, ensure_ascii=False)
                else:
                    result = json.dumps({'ok': False, 'error': '工具暫時無法完成操作，請稍後重試或使用生活面板。'}, ensure_ascii=False)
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
    
    def get_has_restorer(self) -> dict[str, bool]:
        has_restorers: dict[str, bool] = {}
        for tool_name, tool in self.tools_dict.items():
            has_restorers[tool_name] = tool.has_restorer()
        return has_restorers
    
    def save_tool_schemas(self):
        json_path = RESULTS_DIR / "tool_schemas.json"
        
        dat: dict[str, object] = {}
        dat["schemas"] = self.tool_schemas
        dat["prefills"] = self.get_prefills()
        dat["has_restorer"] = self.get_has_restorer()
        
        with json_path.open("w", encoding="utf-8") as file:
            json.dump(dat, file, indent=2, ensure_ascii=False)

    def show(self):
        print()
        print("----- Test -----")
        print(f"cog_names: {self.cog_names}")
        print(f"tools: {self.tools}")
        print(f"tool_names: {self.tool_names}")
        print(f"tools_dict: {self.tools_dict}")
        print()
        print("tool_prefills:")
        tools_prefills = self.get_prefills()
        tools_prefills_text = json.dumps(tools_prefills, indent=2, ensure_ascii=False)
        print(tools_prefills_text)
        
        print()
        print("Tool Information:")
        for tool in self.tools:
            print(f"Tool '{tool.name}'")
            print(f"\t Has prefills: {tool.has_prefills()}")
            if tool.has_prefills():
                print(f"\t Prefills: {tool.prefills_list}")
            print(f"\t Has restorer: {tool.has_restorer()}")

        self.save_tool_schemas()


if __name__ == "__main__":
    tools_init = []
    TestToolbox = Toolbox(tools=tools_init)
    
    TestToolbox.show()

