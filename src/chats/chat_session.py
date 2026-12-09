from __future__ import annotations

import json
from typing import TYPE_CHECKING, Callable, TypeAlias
from copy import deepcopy
import asyncio
import functools

from openai import OpenAI
from openai.types.chat import ChatCompletionMessageParam
from openai.types.chat import ChatCompletionMessage
from openai.types.chat import ChatCompletionToolUnionParam
from openai.types import ChatModel

from src.utils.definition import ConversationMode, ToolType
from src.utils.tool_utils import generate_schema

from src.utils import Logger

if TYPE_CHECKING:
    from src.agent.agent_service import AIService
    from src.agent.agent_toolbox import Toolbox, UndoRecord

StateProvider: TypeAlias = Callable[[str], str | None]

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
    
    __user_id: str | None = None
    __user_name: str | None = None
    
    def __init__(
        self, client: OpenAI, model_name: ChatModel | str, 
        instructions: str | None = None, 
        user_id: str | None = None,
        user_name: str | None = None,
        histories: list[ChatCompletionMessageParam] | None = None,
        tool_schemas: list[ChatCompletionToolUnionParam] | None = None,
        state_provider: StateProvider | None = None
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
        
        # Tool Schemas
        self.__tool_schemas = list(tool_schemas) if tool_schemas is not None else []
        
        # Dynamic State Provider
        self.__state_provider = state_provider
        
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
    
    # -- Tool Call --
    def _get_prefills(self) -> dict[str, object]:
        prefills: dict[str, object] = {}
        if self.__user_name is not None:
            prefills["user_name"] = self.__user_name
        if self.__user_id is not None:
            prefills["user_id"] = self.__user_id
        return prefills

    def handle_tool_calls(
        self, message: ChatCompletionMessage,
        histories: list[ChatCompletionMessageParam],
        undo_stack: list[UndoRecord] | None = None
    ) -> bool:
        
        # Prepare prefills
        prefills = self._get_prefills()
        
        tool_executed = False
        if message.tool_calls:
            histories.append(message.model_dump(exclude_none=True))
            
            for call in message.tool_calls:
                name = call.function.name
                args_text = call.function.arguments
                if self.__tool_box:
                    succeeded, result = self.__tool_box.process_tool(
                        name, args_text, prefills=prefills, undo_stack=undo_stack
                    )
                else:
                    succeeded = False
                    result = "Sorry, the tool proccessor is currently unavailable now. Please report to the user."
                    Logger.warning(f"[TOOLBOX] {result}")
                histories.append({"role": "tool", "tool_call_id": call.id, "content": result})
            
            tool_executed = True
        
        return tool_executed
    
    def _build_messages(
        self,
        histories: list[ChatCompletionMessageParam]
    ) -> list[ChatCompletionMessageParam]:
        messages = histories.copy()

        # Dynamically inject domain state from external provider
        if self.__state_provider and self.__user_id:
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

        return messages
    
    async def send_chat(self, prompt: str, new_user_name: str | None = None) -> str | None:
        """
        Engage chat with the AI in a continuous chat session asynchronously

        Args:
            prompt (str): The prompt

        Returns:
            str | None: The chat response text if success, else None
        """
        return await self.run_blocking(self.send_chat_sync, prompt, new_user_name)
    
    def send_chat_sync(self, prompt: str, new_user_name: str | None = None) -> str | None:
        """Engage chat with the AI in a continuous chat session

        Args:
            prompt (str): The prompt

        Returns:
            str | None: The chat response text if success, else None
        """
        # User name
        name_modified = self.set_user_name(new_user_name)
        if name_modified:
            self.__histories.append({"role": "system", "content": f"Note that the name of the user has changed to '{new_user_name}'."})
        
        # Make a copy of the histories when prompting
        histories = self.__histories.copy()
        histories.append({"role": "user", "content": prompt})
        
        # Per-call undo stack populated lazily as tools are invoked
        undo_stack: list[UndoRecord] = []
        
        Logger.info("The AI is thinking...")
        
        try:
            # Limit the tool calling rounds
            max_tool_rounds = 5
            
            # Accumulate content from all assistant responses
            response_contents: list[str] = []
            
            for _ in range(max_tool_rounds + 1):
                response = self.__client.chat.completions.create(
                    model=self.__model_name,
                    messages=self._build_messages(histories),
                    temperature=0.3,
                    max_tokens=2048,
                    extra_body={"chat_template_kwargs": {"enable_thinking": False}},
                    stream=False,
                    tools=self.__tool_schemas, tool_choice="auto"
                )
                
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
                if response_message.content:
                    response_contents.append(response_message.content)
                
                # Handle tool calls
                if response_message.tool_calls:
                    self.handle_tool_calls(response_message, histories, undo_stack=undo_stack)
                    continue
            
                # Add the AI's respones to the histories
                histories.append(response_message.model_dump(exclude_none=True))
                
                # Copy back the histories if succeeded
                self.__histories = histories.copy()
                del histories
                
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
