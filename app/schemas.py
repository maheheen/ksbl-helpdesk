"""Request bodies accepted by the API. Pydantic rejects anything else with a 422 before our code runs."""
from typing import Literal

from pydantic import BaseModel, Field

from .core.config import MAX_QUESTION_CHARS


class Msg(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    history: list[Msg] = Field(default_factory=list, max_length=50)
    conversation_id: int | None = None


class FeedbackIn(BaseModel):
    chat_id: int
    value: int = Field(ge=-1, le=1)
    vote_token: str | None = Field(default=None, max_length=64)   # given with the answer; saved chats use the login


class Creds(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=200)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)


class ForgotIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class ResetIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)


class RecoverIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    code: str = Field(min_length=8, max_length=64)
    new_password: str = Field(min_length=1, max_length=200)


class PasswordConfirm(BaseModel):
    password: str = Field(min_length=1, max_length=200)


# ---- admin ------------------------------------------------------------------------------------------------
class RoleChange(BaseModel):
    role: Literal["user", "admin"]          # "owner" can only be given in the server configuration


class StatusChange(BaseModel):
    disabled: bool



class DocStatusIn(BaseModel):
    hidden: bool
