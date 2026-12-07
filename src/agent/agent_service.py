from __future__ import annotations

from openai import OpenAI
from openai.types.chat import ChatCompletionMessageParam
from openai.types.chat import ChatCompletionToolUnionParam
from openai.types import ChatModel

import os
import json

from src.data.api import *
from src.utils import Logger, RESULTS_DIR, load_instructions
from src.chats import ChatSession
from src.agent.agent_toolbox import Toolbox

from src.core.services import history_manager

class AIService:
    __client: OpenAI | None
    __model_name: ChatModel | str
    __instructions: str
    __chat_sessions: dict[str, ChatSession]
    
    __toolbox: Toolbox
    
    __session_histories: dict[str, list[ChatCompletionMessageParam]]
    
    __tool_schemas: list[ChatCompletionToolUnionParam]
    
    local_save: bool
    local_load: bool
    
    def __init__(self):
        self.__chat_sessions = {}
        self.__model_name = LLM_MODEL or "qwen2.5:3b"
        
        Logger.info(f"Initializing with model name {self.__model_name}")
        
        # Instructions & Course Catalog
        instructions = load_instructions()
        #instructions += "\n\n"
        
        self.__instructions = instructions
        
        # Histories
        self.__session_histories = {}
        self.local_save = True
        self.local_load = False
        if self.local_load:
            self.load_all_histories_local()
        
        # Tools
        tools_init = []
        self.__toolbox = Toolbox(tools=tools_init)
        self.__tool_schemas = self.__toolbox.tool_schemas
        
        try:
            base_url = LLM_BASE_URL or "http://127.0.0.1:8000/v1"
            Logger.info(f"LLM Base URL: {base_url}")
            api_key = os.getenv("LLM_API_KEY", "classroom-internal")
            timeout = float(os.getenv("LLM_TIMEOUT", "120"))
            
            self.__client = OpenAI(
                base_url=base_url,
                api_key=api_key,
                timeout=timeout,
                max_retries=0,
            )
        except Exception as err:
            Logger.warning("Failed instantiating AI client")
            Logger.warning(f"{err.__class__.__name__}: {err}")
            self.__client = None
    
    @property
    def model_name(self) -> ChatModel | str:
        return self.__model_name
    
    def _build_student_state_prompt(self, user_id: str) -> str:
        """State provider callback injected into ChatSession."""
        """
        profile = profile_manager.get_or_create_user_profile(user_id)
        mode: ConversationMode = "planning" if profile.is_ready else "gathering"
        profile_data = json.dumps(profile.to_dict(), ensure_ascii=False)

        if mode == "gathering":
            state_instruction = (
                f"CONVERSATION MODE: {mode}\n"
                "Collect the missing student information through conversation. "
                "Use update_student_profile when the student provides information. "
                "Do not recommend courses yet. "
                f"Missing fields: {profile.missing_fields()}"
            )
        else:
            state_instruction = (
                f"CONVERSATION MODE: {mode}\n"
                "The student profile is complete. You may now search and "
                "recommend courses using the available tools."
            )

        Logger.info(f"CONVERSATION MODE: {mode}")
        return f"{state_instruction}\nCurrent student profile: {profile_data}"
        """
    
    # --- Chat Engage API ---
    def get_chat_session(self, user_id: str, user_name: str | None = None) -> ChatSession:
        if user_id not in self.__chat_sessions:
            # Get previous chat histories from history manager
            prev_histories = history_manager.session_histories.get(user_id, [])
            if self.local_load:
                prev_histories = self.__session_histories.get(user_id, [])
            
            if prev_histories:
                Logger.info(f"Previous history for user '{user_id}' found.")
            
            new_chat = ChatSession(
                self.__client, self.__model_name, 
                instructions=self.__instructions, 
                user_name=user_name,
                user_id=user_id,
                histories=prev_histories,
                tool_schemas=self.__tool_schemas
            )
            new_chat.pass_service(self, toolbox=self.__toolbox)
            
            self.__chat_sessions[user_id] = new_chat
            Logger.info(f"Created new chat session for user '{user_id}' with model [{self.__model_name}].")
        
        return self.__chat_sessions[user_id]
    
    def chat_engage_sync(self, user_id: str, prompt: str, user_name: str | None = None) -> str:
        chat_session = self.get_chat_session(user_id, user_name)
        respond = chat_session.send_chat_sync(prompt, user_name)
        if respond is not None:
            # Pass to history manager
            self.pass_user_chat_histories(user_id)
            
            if self.local_save:
                self.save_all_histories_local()
            
            return respond
        else:
            return "❌ Some error occured when calling the AI. Please check the log message."
    
    async def chat_engage(self, user_id: str, prompt: str, user_name: str | None = None) -> str:
        chat_session = self.get_chat_session(user_id, user_name)
        respond = await chat_session.send_chat(prompt, user_name)
        if respond is not None:
            # Pass to history manager
            self.pass_user_chat_histories(user_id)
            
            if self.local_save:
                self.save_all_histories_local()
            
            return respond
        else:
            return "❌ Some error occured when calling the AI. Please check the log message."
    
    def reset_user(self, user_id: str):
        self.clear_chat_histories(user_id)
        
        if self.local_save:
            self.save_all_histories_local()
    
    def clear_chat_histories(self, user_id: str) -> bool:
        if user_id in self.__chat_sessions:
            cleared = self.__chat_sessions[user_id].clear()
            if cleared:
                Logger.info(f"Chat session cleared for user '{user_id}'")
            else:
                Logger.info(f"Chat session for user '{user_id}' is empty")
            
            # Pass to history manager
            self.pass_user_chat_histories(user_id)
            
            if self.local_save:
                self.save_all_histories_local()
                
            return cleared
        
        if user_id in self.__session_histories:
            cleared = False
            if self.__session_histories[user_id]:
                self.__session_histories[user_id].clear()
                cleared = True
            
            if self.local_save:
                self.save_all_histories_local()
            
            # Pass to history manager
            self.pass_user_chat_histories(user_id)
            
            return cleared
            
        return False
    
    # --- Chat History ---
    def get_chat_histories(self, user_id: str) -> list[ChatCompletionMessageParam]:
        """Export histories of a chat session, and update session_histories"""
        if user_id in self.__chat_sessions:
            histories = self.__chat_sessions[user_id].histories
            self.__session_histories[user_id] = histories
            return histories.copy()
        
        if user_id in self.__session_histories:
            return self.__session_histories[user_id].copy()
        
        Logger.info(f"No recent chat histories found for user '{user_id}'")
        return []
    
    # --- Pass history to history manager ---
    def pass_user_chat_histories(self, user_id: str):
        """Export the chat histories of a specific user"""
        user_histories = self.get_chat_histories(user_id)
        history_manager.pass_history(user_id, user_histories)
    
    def pass_all_chat_histories(self):
        """Export and pass chat histories to history manager"""
        user_ids = self.__chat_sessions.keys()
        for user_id in user_ids:
            user_histories = self.get_chat_histories(user_id)
            history_manager.pass_history(user_id, user_histories)
    
    # --- Save to json file and load ---
    def save_chat_histories(self, user_id: str, file_name: str):
        if not file_name:
            Logger.warning("File name is empty")
            return
        
        if not file_name.endswith(".json"):
            file_name += ".json"
        
        histories = self.get_chat_histories(user_id)
        if not histories:
            Logger.info(f"Chat history for user '{user_id}' is empty or not found, don't save")
            return
        
        dat: dict[str, object] = {}
        dat["model_name"] = self.__model_name
        dat["instructions"] = self.__instructions
        dat["user_id"] = user_id
        dat["histories"] = histories
        
        json_path = RESULTS_DIR / file_name
        try:
            with json_path.open("w", encoding="utf-8") as file:
                json.dump(dat, file, indent=2, ensure_ascii=False)
            Logger.info(f"Chat history for user '{user_id}' with model [{self.__model_name}] saved to file '{file_name}'")
        except Exception as err:
            Logger.warning(f"Failed saving the exported history & profile")
            Logger.warning(f"{err.__class__.__name__}: {err}")
    
    def save_all_histories_local(self):
        dat: dict[str, object] = {}
        dat["model_name"] = self.__model_name
        dat["instructions"] = self.__instructions
        
        for user_id, chat_session in self.__chat_sessions.items():
            self.__session_histories[user_id] = chat_session.histories
        dat["histories"] = self.__session_histories
        
        json_path = RESULTS_DIR / "histories.json"
        with json_path.open("w", encoding="utf-8") as file:
            json.dump(dat, file, indent=2, ensure_ascii=False)
    
    def load_all_histories_local(self):
        dat: dict[str, object] = {}
        
        json_path = RESULTS_DIR / "histories.json"
        if os.path.exists(json_path):
            Logger.info("Previous histories exists, load it")
            with json_path.open("r", encoding="utf-8") as file:
                dat = json.load(file)
        
        self.__session_histories = dat.get("histories", {})
    
    # -- Test --
    def print_available_models(self):
        available_models = sorted(m.id for m in self.__client.models.list().data)
        print("Available models:")
        for name in available_models:
            print(" -", name)


AgentService = AIService()


if __name__ == "__main__":
    AgentService.print_available_models()
