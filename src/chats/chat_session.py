from __future__ import annotations

import json
from typing import TYPE_CHECKING, Callable, TypeAlias
from copy import deepcopy
import asyncio
import functools
import threading
from datetime import datetime, timedelta, timezone

from openai import OpenAI
from openai.types.chat import ChatCompletionMessageParam
from openai.types.chat import ChatCompletionMessage, ChatCompletion
from openai.types.chat import ChatCompletionToolUnionParam
from openai.types import ChatModel

from src.utils.definition import ConversationMode, ToolType
from src.utils.tool_utils import generate_schema

from src.utils import Logger

if TYPE_CHECKING:
    from src.agent.agent_service import AIService
    from src.agent.agent_toolbox import Toolbox, UndoRecord

StateProvider: TypeAlias = Callable[[str], str | None]
# Filter callback: (user_id, all_tool_schemas) -> filtered_tool_schemas
ToolFilter: TypeAlias = Callable[[str | None, list[ChatCompletionToolUnionParam]], list[ChatCompletionToolUnionParam]]

class ChatSession:
    __service: AIService | None
    __tool_box: Toolbox | None
    
    __client: OpenAI
    __model_name: ChatModel | str
    __instructions: str | None = None
    __init_histories: list[ChatCompletionMessageParam]
    __histories: list[ChatCompletionMessageParam]
    
    __tool_schemas: list[ChatCompletionToolUnionParam]
    __state_provider: StateProvider | None
    __tool_filter: ToolFilter | None
    
    __allow_household: bool
    
    __user_id: str | None = None
    __user_name: str | None = None
    
    def __init__(
        self, client: OpenAI, model_name: ChatModel | str, 
        instructions: str | None = None, 
        user_id: str | None = None,
        user_name: str | None = None,
        histories: list[ChatCompletionMessageParam] | None = None,
        tool_schemas: list[ChatCompletionToolUnionParam] | None = None,
        state_provider: StateProvider | None = None,
        tool_filter: ToolFilter | None = None,
        confirm_writes: bool = False
    ):
        # Service & Toolbox
        self.__service = None
        self.__tool_box = None
        
        # AI Client
        self.__client = client
        self.__model_name = model_name
        self.__instructions = instructions
        
        # User name & id
        self.__user_id = user_id
        self.__user_name = user_name
        
        # Tool Schemas, Filter
        self.__tool_schemas = list(tool_schemas) if tool_schemas is not None else []
        self.__tool_filter = tool_filter
        
        # Dynamic State Provider
        self.__state_provider = state_provider
        self.__confirm_writes = confirm_writes
        self.__pending_drafts = []
        self.__turn_time = None
        self.__current_prompt = ''
        self.__tool_feedback = []
        self.__allow_household = True
        self.__lock = threading.RLock()
        
        # Histories
        self.__init_histories = []
        self.__init_histories = self._get_init_histories()
        
        self.__histories = list(histories) if histories is not None else []
        if not self.__histories:
            Logger.info(f"Initializing chat session history for user '{user_name}'")
            self.__histories.extend(self.__init_histories)
        else:
            # Update instructions
            if self.__histories[0]["role"] == "system":
                if self.__instructions and self.__instructions != self.__histories[0]["content"]:
                    self.__histories[0]["content"] = self.__instructions
    
    @staticmethod
    async def run_blocking(func, *args, **kwargs):
        """Auxiliary tool: Add synchronized functions to a thread pool for execution."""
        loop = asyncio.get_running_loop()
        # Use partial fixed parameters to assign the task to a pre-defined Executor for execution.
        return await loop.run_in_executor(None, functools.partial(func, *args, **kwargs))
    
    def _get_init_histories(self) -> list[ChatCompletionMessageParam]:
        init_histories = []
        if self.__instructions:
            init_histories.append(
                {"role": "system", "content": self.__instructions}
            )
        if self.__user_name:
            init_histories.append(
                {"role": "system", "content": f"The name of the user is '{self.__user_name}'. You can call the user by his or her name."}
            )
        return init_histories

    def pass_service(self, service: AIService, toolbox: Toolbox | None = None):
        self.__service = service
        if toolbox:
            self.__tool_box = toolbox
    
    def set_model_name(self, model_name: ChatModel | str):
        self.__model_name = model_name
    
    def set_user_name(self, user_name: str | None = None) -> bool:
        modified = False
        if user_name:
            modified = user_name != self.__user_name
            self.__user_name = user_name
        
        if modified:
            Logger.info(f"User name has changed to '{user_name}'")
        return modified
    
    @property
    def histories(self) -> list[ChatCompletionMessageParam]:
        return self.__histories.copy()
    
    # -- Tool Filtering & Prefills --
    def _get_active_schemas(self) -> list[ChatCompletionToolUnionParam]:
        """Return dynamically filtered tool schemas for the current turn."""
        if self.__tool_filter is not None:
            return self.__tool_filter(self.__user_id, self.__tool_schemas)
        return self.__tool_schemas
    
    def _get_prefills(self) -> dict[str, object]:
        prefills: dict[str, object] = {}
        if self.__user_name is not None:
            prefills["user_name"] = self.__user_name
        if self.__user_id is not None:
            prefills["user_id"] = self.__user_id
        prefills["allow_household"] = self.__allow_household
        if self.__confirm_writes and self.__allow_household:
            prefills.update(confirm_writes=True, draft_sink=self.__pending_drafts,
                            user_prompt=self.__current_prompt, turn_time=self.__turn_time)
        return prefills
    
    # -- Tool Call --
    def take_pending_drafts(self):
        with self.__lock:
            drafts, self.__pending_drafts = self.__pending_drafts, []
            return drafts

    def handle_tool_calls(
        self, message: ChatCompletionMessage,
        histories: list[ChatCompletionMessageParam],
        undo_stack: list[UndoRecord] | None = None,
        allowed_names: set[str] | None = None
    ) -> bool:
        
        # Prepare prefills
        prefills = self._get_prefills()
        
        tool_executed = False
        if message.tool_calls:
            histories.append(message.model_dump(exclude_none=True))
            
            for call in message.tool_calls:
                name = call.function.name
                args_text = call.function.arguments
                
                if allowed_names is not None and name not in allowed_names:
                    result = f"Tool '{name}' is not permitted in the current conversation state."
                    Logger.warning(f"[TOOLBOX] Blocked disallowed tool call: '{name}'")
                elif self.__tool_box:
                    succeeded, result = self.__tool_box.process_tool(
                        name, args_text, prefills=prefills, undo_stack=undo_stack
                    )
                else:
                    succeeded = False
                    result = "Sorry, the tool proccessor is currently unavailable now. Please report to the user."
                    Logger.warning(f"[TOOLBOX] {result}")
                
                histories.append({"role": "tool", "tool_call_id": call.id, "content": result})
                
                try:
                    data = json.loads(result)
                except (TypeError, json.JSONDecodeError):
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                self.__tool_feedback.append({'name': name, 'ok': succeeded and data.get('ok', True),
                                             'error': data.get('error', result)})
            
            tool_executed = True
        
        return tool_executed
    
    def _build_messages(
        self,
        histories: list[ChatCompletionMessageParam],
        *,
        turn_time: datetime | None = None,
    ) -> list[ChatCompletionMessageParam]:
        # Trim complete user turns, preserving tool-call/result pairs within each turn.
        user_starts = [i for i, m in enumerate(histories) if m.get('role') == 'user']
        if len(user_starts) > 20:
            cut = user_starts[-20]
            messages = [m for m in histories[:user_starts[0]] if m.get('role') == 'system'] + histories[cut:]
        else:
            messages = histories.copy()

        # Override system instructions when outside the household server
        if not self.__allow_household:
            non_household_instruction = (
                "你是一個友善的 AI 助理，使用繁體中文簡短回覆。\n"
                "目前對話位於一般伺服器（非家庭伺服器），你沒有存取任何家庭任務、庫存、食材、備註或分帳工具的權限。\n"
                "請直接回答使用者的問題；如果使用者要求查詢或操作家庭資料、庫存或分帳，請禮貌告知需在指定的家庭伺服器中使用。"
            )
            if messages and messages[0].get("role") == "system":
                messages[0] = {"role": "system", "content": non_household_instruction}
            else:
                messages.insert(0, {"role": "system", "content": non_household_instruction})
        
        # Dynamically inject domain state from external provider
        if self.__allow_household and self.__state_provider and self.__user_id:
            state_prompt = self.__state_provider(self.__user_id)
            if state_prompt:
                state_message: ChatCompletionMessageParam = {
                    "role": "system",
                    "content": state_prompt
                }
                insert_at = next(
                    (
                        i for i, message in enumerate(messages)
                        if message.get("role") != "system"
                    ),
                    len(messages)
                )
                messages.insert(insert_at, state_message)

        # Supply a fresh clock for each user turn, without persisting it in history.
        # Keep the same reference across tool rounds if a turn crosses midnight.
        local_time = (turn_time or datetime.now(timezone.utc)).astimezone(
            timezone(timedelta(hours=8))
        )
        clock_message: ChatCompletionMessageParam = {
            "role": "system",
            "content": (
                "Authoritative runtime clock for this user turn.\n"
                "Timezone: Asia/Taipei (UTC+08:00).\n"
                f"Current local datetime: {local_time.isoformat(timespec='seconds')}\n"
                f"Today: {local_time.date().isoformat()}\n"
                f"Tomorrow: {(local_time + timedelta(days=1)).date().isoformat()}\n"
                "Resolve relative dates such as 今天/明天/後天 using this clock, "
                "not dates in examples, training data, or older conversation history. "
                "For user times without a timezone, use Taiwan time. "
                "Send dates to tools as ISO 8601 timestamps including the timezone. "
                "Preserve explicitly specified dates; ask for clarification if ambiguous. "
                "If a tool rejects a past deadline, recheck the requested date against "
                "this clock. Do not claim the task was created unless the tool succeeded."
            ),
        }
        insert_at = next(
            (i for i, message in enumerate(messages) if message.get("role") != "system"),
            len(messages),
        )
        messages.insert(insert_at, clock_message)
        return messages
    
    async def send_chat(
        self, prompt: str, new_user_name: str | None = None, allow_household: bool = True
    ) -> str | None:
        """
        Engage chat with the AI in a continuous chat session asynchronously

        Args:
            prompt (str): The prompt

        Returns:
            str | None: The chat response text if success, else None
        """
        return await self.run_blocking(self.send_chat_sync, prompt, new_user_name, allow_household)
    
    def send_chat_sync(
        self, prompt: str, new_user_name: str | None = None, allow_household: bool = True
    ) -> str | None:
        with self.__lock:
            return self._send_chat_sync(prompt, new_user_name, allow_household)

    def _send_chat_sync(
        self, prompt: str, new_user_name: str | None = None, allow_household: bool = True
    ) -> str | None:
        """Engage chat with the AI in a continuous chat session

        Args:
            prompt (str): The prompt

        Returns:
            str | None: The chat response text if success, else None
        """
        if allow_household:
            Logger.info("[LifeTogether] Household enabled")
        else:
            Logger.info("[Assistant] Currently in normal server")
        
        # User name
        name_modified = self.set_user_name(new_user_name)
        if name_modified:
            self.__histories.append({"role": "system", "content": f"Note that the name of the user has changed to '{new_user_name}'."})
        
        # Make a copy of the histories when prompting
        histories = self.__histories.copy()
        histories.append({"role": "user", "content": prompt})
        turn_time = datetime.now(timezone.utc)
        self.__turn_time = turn_time
        self.__current_prompt = prompt
        self.__pending_drafts = []
        self.__tool_feedback = []
        self.__allow_household = allow_household
        
        # Per-call undo stack populated lazily as tools are invoked
        undo_stack: list[UndoRecord] = []
        
        Logger.info("The AI is thinking...")
        
        try:
            # Limit the tool calling rounds
            max_tool_rounds = 5
            
            # Accumulate content from all assistant responses
            response_contents: list[str] = []
            
            for _ in range(max_tool_rounds + 1):
                active_schemas = self._get_active_schemas()
                allowed_names = {
                    s.get("function", {}).get("name", "")
                    for s in active_schemas
                }
                
                api_kwargs: dict[str, object] = {
                    "model": self.__model_name,
                    "messages": self._build_messages(histories, turn_time=turn_time),
                    "temperature": 0.3,
                    "max_tokens": 2048,
                    "extra_body": {"chat_template_kwargs": {"enable_thinking": False}},
                    "stream": False,
                }
                if active_schemas:
                    api_kwargs["tools"] = active_schemas
                    api_kwargs["tool_choice"] = "auto"
                
                response: ChatCompletion = self.__client.chat.completions.create(**api_kwargs)
                
                choice = response.choices[0]
                response_message = choice.message
                
                Logger.info("The AI responded!")
                Logger.info(f"Finish Reason: {choice.finish_reason}")
                Logger.info(f"Completion Tokens: {response.usage.completion_tokens}")
                    
                # When truncated, no tools are executed, and the results of the current round are not saved.
                # Restore all tool states on truncation
                if choice.finish_reason == "length":
                    Logger.warning("AI response was truncated due to token limit.")
                    if self.__tool_box:
                        self.__tool_box.rollback(undo_stack)
                    return None
                
                # Collect content even when tool_calls exist
                if response_message.content and not response_message.tool_calls:
                    response_contents.append(response_message.content)
                
                # Handle tool calls
                if response_message.tool_calls:
                    self.handle_tool_calls(
                        response_message, histories,
                        undo_stack=undo_stack,
                        allowed_names=allowed_names,
                    )
                    continue
            
                # Add the AI's respones to the histories
                histories.append(response_message.model_dump(exclude_none=True))
                
                # Copy back the histories if succeeded
                self.__histories = histories.copy()
                del histories
                
                if self.__pending_drafts:
                    return '已整理好草稿，請查看下方卡片並確認。確認前尚未變更任務、庫存或帳款。'
                if self.__confirm_writes:
                    from src.agent.action_drafts import TOOL_OPERATIONS
                    failed_writes = [f for f in self.__tool_feedback if f['name'] in TOOL_OPERATIONS and not f['ok']]
                    if failed_writes:
                        return '這次操作尚未完成：' + str(failed_writes[-1]['error'])[:1200]
                return "\n".join(response_contents) or ""
            
            raise RuntimeError("Maximum tool calling rounds exceeded")
            
        except Exception as err:
            Logger.warning("Chat API Error")
            Logger.warning(f"{err.__class__.__name__}: {err}")
            # Restore all tool states on any API or runtime exception
            if self.__tool_box:
                self.__tool_box.rollback(undo_stack)
            return None
    
    def clear(self) -> bool:
        """Clears and re-initiates the chat history of the chat session"""
        if self.__histories:
            self.__histories.clear()
            self.__histories.extend(self.__init_histories)
            return True
        
        return False


if __name__ == "__main__":
    chat = ChatSession(client=None, model_name="classroom-llm", user_name="Test")

