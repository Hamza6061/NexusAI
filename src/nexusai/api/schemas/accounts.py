"""Private pilot account contracts; secrets are never part of responses."""

import re

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from nexusai.application.services.passwords import validate_password


class AccountEmail(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    email: str = Field(min_length=3, max_length=254)

    @field_validator("email")
    @classmethod
    def canonical_email(cls, value: str) -> str:
        # Keep the pilot's existing ASCII email identity and canonicalisation.
        local, separator, domain = value.partition("@")
        if (
            separator != "@"
            or not re.fullmatch(r"[A-Za-z0-9_+.-]{1,64}", local)
            or local.startswith(".")
            or local.endswith(".")
            or ".." in local
            or "." not in domain
            or any(
                not re.fullmatch(
                    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label
                )
                for label in domain.split(".")
            )
        ):
            raise ValueError("Enter a valid email identifier.")
        return value.lower()


class AccountRegistrationEmail(AccountEmail):
    invitation: SecretStr | None = None

    @field_validator("invitation")
    @classmethod
    def check_invitation(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not re.fullmatch(
            r"[A-Za-z0-9_-]{43}", value.get_secret_value()
        ):
            raise ValueError("Invalid invitation code.")
        return value


class AccountPassword(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    password: SecretStr

    @field_validator("password")
    @classmethod
    def check_password(cls, value: SecretStr) -> SecretStr:
        validate_password(value.get_secret_value())
        return value


class AccountCredentials(AccountEmail, AccountPassword):
    """The existing credentials contract."""


class AccountEmailCompletion(AccountPassword):
    """Code redemption and password in one bounded POST body."""

    code: SecretStr

    @field_validator("code")
    @classmethod
    def check_code(cls, value: SecretStr) -> SecretStr:
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", value.get_secret_value()):
            raise ValueError("Invalid email code.")
        return value


class AccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    created_at: int
