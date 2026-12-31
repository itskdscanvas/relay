from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, SecretStr
from pydantic_core import PydanticCustomError

# Lengths and formats are checked by the service, so that pages and API share one set of rules
# and one set of messages.


def _encodable[T: (str, SecretStr)](value: T) -> T:
    """JSON can spell half a character, such as "\\ud800". It can't be hashed or stored."""
    text = value.get_secret_value() if isinstance(value, SecretStr) else value
    try:
        text.encode()
    except UnicodeEncodeError:
        raise PydanticCustomError("unicode", "Must be valid Unicode text.") from None
    return value


Text = Annotated[str, AfterValidator(_encodable)]
Password = Annotated[SecretStr, AfterValidator(_encodable)]


class RegisterRequest(BaseModel):
    email: Text
    password: Password
    password_confirmation: Password


class LoginRequest(BaseModel):
    email: Text
    password: Password


class UserOut(BaseModel):
    id: UUID
    email: str


class SessionOut(BaseModel):
    user: UserOut
    expires_at: datetime
    csrf_token: str
    """Send this back as X-CSRF-Token with every state-changing request that uses the cookie."""
