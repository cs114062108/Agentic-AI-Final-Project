from __future__ import annotations

import json
import asyncio
from typing import Sequence

import discord
from discord import User, Member
from discord import Interaction

# Bot
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from src.core.bot_engine import BotEngine

# API
from src.data.api import *
# Load
from src.utils import loader
from src.utils.loader import SAVES_DIR
# Logger
from src.utils import Logger

# Chat History Data
from openai.types.chat import ChatCompletionMessageParam
from src.utils import typed_dict_get_keys
from src.utils.definition import OpenAIToolCallFunction, OpenAIToolCall, OpenAIMessageDict, HistoryRow, ToolCallRow, ToolResponseRow

# Google Spreadsheat
import gspread
from gspread import Spreadsheet, Worksheet
from src.core.managers import SpreadManager

class HistoryManager():
    # Spreads
    spread_manager: SpreadManager
    history_spreadsheet_name: str | None
    
    # -- History --
    # History data
    session_histories: dict[str, list[ChatCompletionMessageParam]]
    texts: list[str]
    tool_calls: list[OpenAIToolCall]
    tool_responses: list[OpenAIMessageDict]
    
    # Mappings
    session_names: list[str]
    arg_types: list[str]
    fn_names: list[str]
    strings: list[str]
    
    # Worksheet name
    history_spreadsheet_name: str
    
    # Spread row indexs
    histroy_row_index: str = 0
    session_row_index: str = 0
    fn_name_row_index: str = 0
    string_row_index: str = 0
    text_row_index: str = 0
    fn_call_row_index: str = 0
    fn_res_row_index: str = 0
    
    # History spread rows
    updated: bool
    rows_created: bool
    history_rows: list[HistoryRow]
    session_name_rows: list[dict[str, str]]
    fn_name_rows: list[dict[str, str]]
    string_rows: list[dict[str, str]]
    text_rows: list[dict[str, str]]
    tool_call_rows: list[ToolCallRow]
    tool_response_rows: list[ToolResponseRow]
    
    def __init__(self, spread_manager: SpreadManager):
        self.spread_manager = spread_manager
        
        # Please ensure that the correct spreadsheet name is entered in the environmental variables or here.
        self.history_spreadsheet_name = HISTORY_SPREADSHEET_NAME
        
        # -- History --
        # History data
        self.session_histories = {}
        self.texts = []
        self.tool_calls = []
        self.tool_responses = []
        
        # Mappings
        self.session_names = []
        # 0: str, 1: float, 2: int, 3: bool, 4: json (list/dict/None)
        self.arg_types = ["str", "float", "int", "bool", "json"]
        self.fn_names = []
        self.strings = []
        
        # History spread rows
        self.updated = False
        self.rows_created = False
        self.history_rows = []
        self.session_name_rows = []
        self.fn_name_rows = []
        self.string_rows = []
        self.text_rows = []
        self.tool_call_rows = []
        self.tool_response_rows = []
    
    # --- History API functions ---
    def pass_history(self, session_name: str, histories: list[ChatCompletionMessageParam]):
        """Pass history data of a chat session to the manager"""
        prev_histories = self.session_histories.get(session_name)
        if prev_histories:
            if prev_histories == histories:
                return
        
        self.session_histories[session_name] = histories
        self.updated = True
        self.rows_created = False
    
    # --- Setup ---
    async def setup(self):
        await self.load_histories_from_spread()
    
    # --- Pass bot and report to owner ---
    def pass_bot(self, bot: BotEngine):
        """Pass the bot to monster_manager"""
        self.bot = bot
        if self.bot is not None:
            Logger.info(f"Bot {self.bot.__class__.__name__} passed to history_manager")
        else:
            Logger.warning("Error passing bot")

    async def report_to_owner(self, issue_text: str):
        if self.bot:
            await self.bot.report_to_owner(issue_text)
    
    # --- Export chat history ---
    def get_chat_histories(self, user: User | Member | str) -> list[ChatCompletionMessageParam]:
        """Get the stored chat history of a user"""
        
        # Get the user id or name
        if isinstance(user, (User, Member)):
            user_id = str(user.id)
            user_name = user.name
        else:
            user_id = str(user)
            user_name = str(user)
            
        histories = self.session_histories.get(user_name, [])
        
        return histories
    
    def get_chat_history_readable(self, user: User | Member | str, max_lenth: int | None = None) -> str:
        """Get the stored chat history of a user in readable markdown format"""
        histories = self.get_chat_histories(user)
        formatted = json.dumps(histories, indent=2, ensure_ascii=False)
        return formatted
    
    # --- Load from rows ---
    async def load_histories_from_spread(self):
        tasks = [
            self.history_worksheet_get_records(),
            self.session_name_worksheet_get_records(),
            self.fn_name_worksheet_get_records(),
            self.strings_worksheet_get_records(),
            self.text_worksheet_get_records(),
            self.fn_call_worksheet_get_records(),
            self.fn_res_worksheet_get_records()
        ]
        
        (
            self.history_rows,
            self.session_name_rows,
            self.fn_name_rows,
            self.string_rows,
            self.text_rows,
            self.tool_call_rows,
            self.tool_response_rows
        ) = await asyncio.gather(*tasks)
        
        self.from_rows()
    
    def from_rows(self, json_debug: bool = False):
        self.mapping_from_rows()
        if json_debug: self.json_save_mappings_dict()
        self.parts_from_rows()
        if json_debug: self.json_save_history_dict()
        self.histories_from_rows()
        if json_debug: self.json_save_history_dict()
    
    def mapping_from_rows(self):
        self.session_names = []
        self.fn_names = []
        self.strings = []
        
        for session_name_row in self.session_name_rows:
            self.session_names.append(str(session_name_row["name"]))
        
        for fn_name_row in self.fn_name_rows:
            self.fn_names.append(str(fn_name_row["name"]))
        
        for string_row in self.string_rows:
            self.strings.append(str(string_row["value"]))
    
    def _deserialize_arg_value(self, raw_val: object, arg_type_idx: int) -> object:
        type_tag = self.arg_types[arg_type_idx]
        if type_tag == "str":
            return self.strings[int(raw_val)]
        elif type_tag == "float":
            return float(raw_val)
        elif type_tag == "int":
            return int(raw_val)
        elif type_tag == "bool":
            if isinstance(raw_val, bool):
                return raw_val
            return str(raw_val).lower() in ("true", "1")
        elif type_tag == "json":
            json_str = self.strings[int(raw_val)]
            return json.loads(json_str)
        return raw_val
    
    def parts_from_rows(self):
        self.texts = []
        self.tool_calls = []
        self.tool_responses = []
        
        for text_row in self.text_rows:
            self.texts.append(str(text_row["text"]))
        
        # Group flattened argument rows back into OpenAIToolCall objects by index
        tool_calls_map: dict[int, tuple[OpenAIToolCall, dict[str, object]]] = {}
        
        for tool_call_row in self.tool_call_rows:
            idx = int(tool_call_row["index"])
            if idx not in tool_calls_map:
                call_obj: OpenAIToolCall = {
                    "id": str(tool_call_row["call_id"]),
                    "type": "function",
                    "function": {
                        "name": self.fn_names[int(tool_call_row["fn_name"])],
                        "arguments": "{}",
                    },
                }
                tool_calls_map[idx] = (call_obj, {})

            call_obj, args_dict = tool_calls_map[idx]
            arg_type_idx = int(tool_call_row["arg_type"])

            if arg_type_idx != -1:
                arg_name = self.strings[int(tool_call_row["arg_name"])]
                arg_val = self._deserialize_arg_value(tool_call_row["arg_value"], arg_type_idx)
                args_dict[arg_name] = arg_val
        
        # Finalize arguments as JSON strings ordered by index
        for idx in sorted(tool_calls_map.keys()):
            call_obj, args_dict = tool_calls_map[idx]
            call_obj["function"]["arguments"] = json.dumps(args_dict, ensure_ascii=False)
            self.tool_calls.append(call_obj)
        
        # Reconstruct tool_responses ordered by index
        for tool_res_row in sorted(self.tool_response_rows, key=lambda r: int(r["index"])):
            res_msg: OpenAIMessageDict = {
                "role": "tool",
                "tool_call_id": str(tool_res_row["call_id"]),
                "content": str(tool_res_row["content"]),
            }
            self.tool_responses.append(res_msg)
    
    def histories_from_rows(self):
        self.session_histories = {}
        
        for history_row in self.history_rows:
            session_name = self.session_names[int(history_row["session_id"])]
            session_history = self.session_histories.setdefault(session_name, [])
            
            role = history_row["role"]
            tool_res_id = int(history_row.get("tool_res_id", -1))
            
            # Reconstruct tool response message directly from tool_responses table
            if role == "tool" and tool_res_id != -1:
                session_history.append(self.tool_responses[tool_res_id].copy())
                continue
            
            history: OpenAIMessageDict = {"role": role}
            
            # Reconstruct content
            text_id = int(history_row["text_id"])
            if text_id != -1:
                history["content"] = self.texts[text_id]
            #elif role == "assistant":
            #    history["content"] = None

            # Reconstruct tool_calls (for assistant messages)
            raw_tc_ids = str(history_row.get("tool_call_ids", "")).strip()
            if raw_tc_ids:
                tc_indices: list[int] = json.loads(raw_tc_ids)
                history["tool_calls"] = [self.tool_calls[i] for i in tc_indices]
            else:
                history["tool_calls"] = []

            session_history.append(history)
    
    # --- Export to spread ---
    def split_histories(self):
        self.texts = []
        self.tool_calls = []
        self.tool_responses = []
        
        for _session_name, histories in self.session_histories.items():
            for msg in histories:
                role = msg.get("role", "user")
                if role == "tool":
                    self.tool_responses.append(msg)
                    continue

                content = msg.get("content")
                if content is not None:
                    self.texts.append(str(content))

                for tc in msg.get("tool_calls") or []:
                    self.tool_calls.append(tc)
    
    def _register_string(self, val: str):
        if val not in self.strings:
            self.strings.append(val)

    def _serialize_arg_value(self, val: object) -> tuple[int, int | float | str]:
        """Return (arg_type_index, encoded_value) for spreadsheet storage."""
        if isinstance(val, bool):
            return self.arg_types.index("bool"), str(val)
        elif isinstance(val, int):
            return self.arg_types.index("int"), val
        elif isinstance(val, float):
            return self.arg_types.index("float"), val
        elif isinstance(val, str):
            self._register_string(val)
            return self.arg_types.index("str"), self.strings.index(val)
        else:
            # Lists, dicts, None, etc. serialized as JSON into strings table
            json_str = json.dumps(val, ensure_ascii=False)
            self._register_string(json_str)
            return self.arg_types.index("json"), self.strings.index(json_str)
    
    def creat_mappings(self):
        self.session_names = []
        self.fn_names = []
        self.strings = []
        
        for session_name, histories in self.session_histories.items():
            if session_name not in self.session_names:
                self.session_names.append(session_name)

            for msg in histories:
                for tc in msg.get("tool_calls") or []:
                    fn_info = tc.get("function", {})
                    fn_name = fn_info.get("name", "")
                    if fn_name and fn_name not in self.fn_names:
                        self.fn_names.append(fn_name)

                    raw_args = fn_info.get("arguments", "{}")
                    try:
                        parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                    except json.JSONDecodeError:
                        parsed_args = {"_raw": str(raw_args)}

                    if isinstance(parsed_args, dict):
                        for arg_name, arg_val in parsed_args.items():
                            self._register_string(str(arg_name))
                            self._serialize_arg_value(arg_val)
    
    def create_mapping_rows(self):
        self.session_name_rows = []
        self.fn_name_rows = []
        self.string_rows = []
        
        for index, session_name in enumerate(self.session_names):
            self.session_name_rows.append({"index": index, "name": session_name})
        
        for index, fn_name in enumerate(self.fn_names):
            self.fn_name_rows.append({"index": index, "name": fn_name})
        
        for index, string in enumerate(self.strings):
            self.string_rows.append({"index": index, "value": string})
    
    def creat_history_rows(self):
        self.history_rows = []
        self.text_rows = []
        self.tool_call_rows = []
        self.tool_response_rows = []
        
        for index, text in enumerate(self.texts):
            self.text_rows.append({"index": index, "text": text})
        
        # -- Flatten tool_calls --
        for index, tc in enumerate(self.tool_calls):
            fn_info = tc.get("function", {})
            fn_name_str = fn_info.get("name", "")
            fn_name_idx = self.fn_names.index(fn_name_str)
            call_id = tc.get("id", f"call_{6767 + index}")

            raw_args = fn_info.get("arguments", "{}")
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
            except json.JSONDecodeError:
                parsed_args = {"_raw": str(raw_args)}

            if isinstance(parsed_args, dict) and parsed_args:
                for arg_name, arg_val in parsed_args.items():
                    arg_type_idx, encoded_val = self._serialize_arg_value(arg_val)
                    self.tool_call_rows.append({
                        "index": index,
                        "call_id": call_id,
                        "fn_name": fn_name_idx,
                        "arg_name": self.strings.index(str(arg_name)),
                        "arg_value": encoded_val,
                        "arg_type": arg_type_idx,
                    })
            else:
                self.tool_call_rows.append({
                    "index": index,
                    "call_id": call_id,
                    "fn_name": fn_name_idx,
                    "arg_name": "",
                    "arg_value": "",
                    "arg_type": -1,
                })
        
        # -- Flatten tool_responses --
        for index, res_msg in enumerate(self.tool_responses):
            self.tool_response_rows.append({
                "index": index,
                "call_id": str(res_msg.get("tool_call_id", "")),
                "content": str(res_msg.get("content", "")),
            })
        
        # -- Flatten histories --
        text_cursor = 0
        tc_cursor = 0
        tr_cursor = 0

        for session_id, (_session_name, histories) in enumerate(self.session_histories.items()):
            for msg_index, msg in enumerate(histories):
                role = msg.get("role", "user")

                if role == "tool":
                    self.history_rows.append({
                        "session_id": session_id,
                        "index": msg_index,
                        "role": role,
                        "text_id": -1,
                        "tool_call_ids": "",
                        "tool_res_id": tr_cursor,
                    })
                    tr_cursor += 1
                    continue

                content = msg.get("content")
                if content is not None:
                    text_id = text_cursor
                    text_cursor += 1
                else:
                    text_id = -1

                msg_tool_calls = msg.get("tool_calls") or []
                if msg_tool_calls:
                    tc_indices = list(range(tc_cursor, tc_cursor + len(msg_tool_calls)))
                    tc_cursor += len(msg_tool_calls)
                    tool_call_ids_str = json.dumps(tc_indices)
                else:
                    tool_call_ids_str = ""

                self.history_rows.append({
                    "session_id": session_id,
                    "index": msg_index,
                    "role": role,
                    "text_id": text_id,
                    "tool_call_ids": tool_call_ids_str,
                    "tool_res_id": -1,
                })
    
    def create_rows(self):
        self.split_histories()
        self.creat_mappings()
        self.create_mapping_rows()
        self.creat_history_rows()
        self.rows_created = True
    
    async def save_histories_to_spread(self) -> bool:
        if not self.updated:
            return False
        
        if not self.rows_created:
            self.create_rows()

        Logger.info("OpenAI chat history updated, saving to spreads")
        
        def to_str_rows(rows: list[dict[str, object]]) -> list[list[str]]:
            return [[str(val) for val in row.values()] for row in rows]
        
        history_srows = to_str_rows(self.history_rows)
        session_name_srows = to_str_rows(self.session_name_rows)
        fn_name_srows = to_str_rows(self.fn_name_rows)
        string_srows = to_str_rows(self.string_rows)
        text_srows = to_str_rows(self.text_rows)
        tool_call_srows = to_str_rows(self.tool_call_rows)
        tool_res_srows = to_str_rows(self.tool_response_rows)
        
        tasks = [
            self.history_worksheet_replace_all(history_srows),
            self.session_name_worksheet_replace_all(session_name_srows),
            self.fn_name_worksheet_replace_all(fn_name_srows),
            self.strings_worksheet_replace_all(string_srows),
            self.text_worksheet_replace_all(text_srows),
            self.fn_call_worksheet_replace_all(tool_call_srows),
            self.fn_res_worksheet_replace_all(tool_res_srows)
        ]
        
        await asyncio.gather(*tasks)
        
        # Reset update state
        self.updated = False
        self.rows_created = False
        return True
    
    # --- Spread Helpers ---    
    async def get_or_create_history_worksheet(self, worksheet_name: str, headers: list[str]) -> Worksheet:
        """Get or create history worksheet"""
        if not self.spread_manager.client:
            return None
        
        return await self.spread_manager.get_or_create_worksheet(self.history_spreadsheet_name, worksheet_name, headers)
    
    async def history_worksheet_overwrite_all(self, worksheet_name: str, headers: list[str], rows: Sequence[Sequence[str | int | float]]):
        sheet = await self.get_or_create_history_worksheet(worksheet_name, headers)
        if not sheet:
            return
        
        await self.spread_manager.sheet_overwrite_all(sheet, headers, rows)
    
    # -- session name --
    async def get_session_name_worksheet(self) -> Worksheet:
        worksheet_name = "session_names"
        headers = ["index", "name"]
        return await self.get_or_create_history_worksheet(worksheet_name, headers)
    
    async def session_name_worksheet_replace_all(self, rows: Sequence[Sequence[str | int | float]]):
        worksheet_name = "session_names"
        headers = ["index", "name"]
        return await self.history_worksheet_overwrite_all(worksheet_name, headers, rows)
    
    async def session_name_worksheet_get_records(self) -> list[dict[str, int | float | str]]:
        sheet = await self.get_session_name_worksheet()
        return await self.spread_manager.sheet_get_all_records(sheet)
    
    # -- fn name --
    async def get_fn_name_worksheet(self) -> Worksheet:
        worksheet_name = "fn_names"
        headers = ["index", "name"]
        return await self.get_or_create_history_worksheet(worksheet_name, headers)
    
    async def fn_name_worksheet_replace_all(self, rows: Sequence[Sequence[str | int | float]]):
        worksheet_name = "fn_names"
        headers = ["index", "name"]
        return await self.history_worksheet_overwrite_all(worksheet_name, headers, rows)
    
    async def fn_name_worksheet_get_records(self) -> list[dict[str, int | float | str]]:
        sheet = await self.get_fn_name_worksheet()
        return await self.spread_manager.sheet_get_all_records(sheet)
    
    # -- strings --
    async def get_strings_worksheet(self) -> Worksheet:
        worksheet_name = "strings"
        headers = ["index", "value"]
        return await self.get_or_create_history_worksheet(worksheet_name, headers)
    
    async def strings_worksheet_replace_all(self, rows: Sequence[Sequence[str | int | float]]):
        worksheet_name = "strings"
        headers = ["index", "value"]
        return await self.history_worksheet_overwrite_all(worksheet_name, headers, rows)
    
    async def strings_worksheet_get_records(self) -> list[dict[str, int | float | str]]:
        sheet = await self.get_strings_worksheet()
        return await self.spread_manager.sheet_get_all_records(sheet)
    
    # -- texts --
    async def get_text_worksheet(self) -> Worksheet:
        worksheet_name = "texts"
        headers = ["index", "text"]
        return await self.get_or_create_history_worksheet(worksheet_name, headers)

    async def text_worksheet_replace_all(self, rows: Sequence[Sequence[str | int | float]]):
        worksheet_name = "texts"
        headers = ["index", "text"]
        return await self.history_worksheet_overwrite_all(worksheet_name, headers, rows)
    
    async def text_worksheet_get_records(self) -> list[dict[str, int | float | str]]:
        sheet = await self.get_text_worksheet()
        return await self.spread_manager.sheet_get_all_records(sheet)
    
    # -- histories --
    async def get_history_worksheet(self) -> Worksheet:
        worksheet_name = "histories"
        headers = typed_dict_get_keys(HistoryRow)
        return await self.get_or_create_history_worksheet(worksheet_name, headers)
    
    async def history_worksheet_replace_all(self, rows: Sequence[Sequence[str | int | float]]):
        worksheet_name = "histories"
        headers = typed_dict_get_keys(HistoryRow)
        return await self.history_worksheet_overwrite_all(worksheet_name, headers, rows)
    
    async def history_worksheet_get_records(self) -> list[dict[str, int | float | str]]:
        sheet = await self.get_history_worksheet()
        return await self.spread_manager.sheet_get_all_records(sheet)
    
    # -- tool calls --
    async def get_fn_call_worksheet(self) -> Worksheet:
        worksheet_name = "tool_calls"
        headers = typed_dict_get_keys(ToolCallRow)
        return await self.get_or_create_history_worksheet(worksheet_name, headers)
    
    async def fn_call_worksheet_replace_all(self, rows: Sequence[Sequence[str | int | float]]):
        worksheet_name = "tool_calls"
        headers = typed_dict_get_keys(ToolCallRow)
        return await self.history_worksheet_overwrite_all(worksheet_name, headers, rows)
    
    async def fn_call_worksheet_get_records(self) -> list[dict[str, int | float | str]]:
        sheet = await self.get_fn_call_worksheet()
        return await self.spread_manager.sheet_get_all_records(sheet)
    
    # -- tool responses --
    async def get_fn_res_worksheet(self) -> Worksheet:
        worksheet_name = "tool_responses"
        headers = typed_dict_get_keys(ToolResponseRow)
        return await self.get_or_create_history_worksheet(worksheet_name, headers)

    async def fn_res_worksheet_replace_all(self, rows: Sequence[Sequence[str | int | float]]):
        worksheet_name = "tool_responses"
        headers = typed_dict_get_keys(ToolResponseRow)
        return await self.history_worksheet_overwrite_all(worksheet_name, headers, rows)
    
    async def fn_res_worksheet_get_records(self) -> list[dict[str, int | float | str]]:
        sheet = await self.get_fn_res_worksheet()
        return await self.spread_manager.sheet_get_all_records(sheet)
    
    # --- JSONfy test ---
    def history_to_dict(self) -> dict[str, object]:
        dat = {}
        dat["histories"] = self.session_histories
        dat["text"] = self.texts
        dat["tool_calls"] = self.tool_calls
        dat["tool_response"] = self.tool_responses
        return dat
    
    def json_save_history_dict(self):
        try:
            path = SAVES_DIR / "histories.json"
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.history_to_dict(), f, indent=2, ensure_ascii=False)
            Logger.info(f"History dict saved to {path}")
        except Exception as e:
            Logger.warning(f"Failed to save history dict: {e}")
    
    def mappings_to_dict(self) -> dict[str, object]:
        dat = {}
        dat["session_names"] = self.session_names
        dat["arg_types"] = [tp for tp in self.arg_types]
        dat["fn_names"] = self.fn_names
        dat["strings"] = self.strings
        return dat

    def json_save_mappings_dict(self):
        try:
            path = SAVES_DIR / "mappings.json"
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.mappings_to_dict(), f, indent=2, ensure_ascii=False)
            Logger.info(f"Mappings dict saved to {path}")
        except Exception as e:
            Logger.warning(f"Failed to save mappings dict: {e}")
    
    def load_rows_from_json(self):
        try:
            path = SAVES_DIR / "rows.json"
            with open(path, "r", encoding="utf-8") as f:
                dat: dict[str, object] = json.load(f)
                
            self.history_rows = dat.get("histories", [])
            self.session_name_rows = dat.get("session_names", [])
            self.fn_name_rows = dat.get("fn_names", [])
            self.string_rows = dat.get("strings", [])
            self.text_rows = dat.get("text", [])
            self.tool_call_rows = dat.get("tool_calls", [])
            self.tool_response_rows = dat.get("tool_responses", [])
            
            Logger.info(f"Rows dict loaded from {path}")
        except Exception as e:
            Logger.warning(f"Failed to laod rows dict: {e}")
    
    def rows_to_dict(self) -> dict[str, object]:
        dat = {}
        dat["session_names"] = self.session_name_rows
        dat["histories"] = self.history_rows
        dat["text"] = self.text_rows
        dat["tool_calls"] = self.tool_call_rows
        dat["tool_responses"] = self.tool_response_rows
        dat["fn_names"] = self.fn_name_rows
        dat["strings"] = self.string_rows
        return dat
    
    def json_save_rows_dict(self):
        try:
            path = SAVES_DIR / "rows.json"
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.rows_to_dict(), f, indent=2, ensure_ascii=False)
            Logger.info(f"Rows dict saved to {path}")
        except Exception as e:
            Logger.warning(f"Failed to save rows dict: {e}")