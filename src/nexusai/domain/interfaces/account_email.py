"""Delivery boundary for owner-protected, opt-in account email flows."""

from typing import Literal, Protocol

EmailPurpose = Literal["register", "reset"]


class AccountEmailSender(Protocol):
    """An injected delivery service, never an API response or log sink."""

    def send_code(
        self, email: str, purpose: EmailPurpose, code: str, expires_in_seconds: int
    ) -> None:
        """Deliver a one-time code to the specified mailbox."""

    def send_reset_notice(self, email: str) -> None:
        """Notify the verified mailbox after a password reset, without secrets."""
