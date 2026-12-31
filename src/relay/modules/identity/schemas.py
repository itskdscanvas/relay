from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, SecretStr

# Lengths and formats are checked by the service, so that pages and API share one set of rules
# and one set of messages.


class RegisterRequest(BaseModel):
    email: str
    password: SecretStr
    password_confirmation: SecretStr


class LoginRequest(BaseModel):
    email: str
    password: SecretStr


class UserOut(BaseModel):
    id: UUID
    email: str


class SessionOut(BaseModel):
    user: UserOut
    expires_at: datetime
    csrf_token: str
    """Send this back as X-CSRF-Token with every state-changing request that uses the cookie."""
