from __future__ import annotations

from typing import TypedDict, TypeAlias, Literal, Callable, Coroutine, Any
from dataclasses import dataclass, asdict

ConversationMode: TypeAlias = Literal["planning", "gathering"]

class ProfileData(TypedDict):
    department: str | None
    year: int | None
    completed_courses: list[str] | None
    interests: list[str] | None
    min_credits: int | None
    max_credits: int | None

@dataclass
class StudentProfile:
    department: str | None = None
    year: int | None = None

    completed_courses: list[str] | None = None
    interests: list[str] | None = None

    min_credits: int | None = None
    max_credits: int | None = None

    def reset(self):
        for field in self.__dict__.keys():
            self.__dict__[field] = None
    
    def missing_fields(self) -> list[str]:
        required = [
            "department",
            "year",
            "completed_courses",
            "interests"
        ]

        return [
            field
            for field in required
            if getattr(self, field) is None
        ]

    @property
    def is_ready(self) -> bool:
        return not self.missing_fields()

    def to_dict(self) -> ProfileData:
        return asdict(self)
    
    @classmethod
    def from_dict(cls, dat: ProfileData) -> "StudentProfile":
        return cls(**dat)

# -- Tool & Schemas --
ToolType: TypeAlias = Callable[[Any], str] | Coroutine[Any, Any, str]
SchemaType: TypeAlias = Literal["function", "custom"]

class ArgItemTypeInfo(TypedDict):
    type: str

class ArgTypeInfo(TypedDict):
    type: str | list[str]
    items: ArgItemTypeInfo

class FuncParam(TypedDict):
    type: Literal["object"]
    properties: dict[str, ArgTypeInfo]
    required: list[str]
    additionalProperties: bool
    strict: bool

class FuncInfo(TypedDict):
    name: str
    description: str
    parameters: FuncParam

class ToolSchema(TypedDict):
    type: SchemaType
    function: FuncInfo

# --- Chat history ---
class OpenAIToolCallFunction(TypedDict):
    name: str
    arguments: str

class OpenAIToolCall(TypedDict):
    id: str
    type: str
    function: OpenAIToolCallFunction

class OpenAIMessageDict(TypedDict, total=False):
    role: str
    content: str | None
    tool_calls: list[OpenAIToolCall]
    tool_call_id: str

class HistoryRow(TypedDict):
    session_id: int
    index: int
    role: Literal["system", "assistant", "user", "tool"]
    text_id: int
    tool_call_ids: str
    tool_res_id: str

class ToolCallRow(TypedDict):
    index: int
    call_id: str
    fn_name: int
    arg_name: int | str
    arg_value: int | float | str
    arg_type: int

class ToolResponseRow(TypedDict):
    index: int
    call_id: str
    content: str

# --- Family ---
class Grocery(TypedDict):
    item_name: str
    amount: int
    unit: str
    last_recorded_by: str
    
class MemberData(TypedDict):
    id: int
    name: int
    role: str
    display_name: int
    joined_time: str

# -- Typed Dict get keys ---
def typed_dict_get_keys(typed_dict: type) -> list[str]:
    """Get all the keys of a class inherited from TypedDict"""
    return list(typed_dict.__annotations__.keys())

if __name__ == "__main__":
    print("----------------------------------")
    print(typed_dict_get_keys(Grocery))
    print(typed_dict_get_keys(MemberData))
    print("----------------------------------")
    
