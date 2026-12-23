"""Validated per-account policy. Overrides can only reduce deployment defaults."""

from pydantic import BaseModel, ConfigDict, Field

from nexusai.core.config import Settings


class AccountQuotas(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    usage_requests_per_day: int | None = Field(default=None, ge=1, le=50_000)
    usage_requests_per_month: int | None = Field(default=None, ge=1, le=1_000_000)
    usage_research_per_day: int | None = Field(default=None, ge=1, le=10_000)
    usage_research_per_month: int | None = Field(default=None, ge=1, le=100_000)
    usage_cloud_calls_per_day: int | None = Field(default=None, ge=1, le=50_000)
    usage_cloud_calls_per_month: int | None = Field(default=None, ge=1, le=1_000_000)
    usage_tokens_per_day: int | None = Field(default=None, ge=1, le=10_000_000_000)
    usage_tokens_per_month: int | None = Field(default=None, ge=1, le=100_000_000_000)
    usage_account_budget_microusd: int | None = Field(
        default=None, ge=1, le=10_000_000_000
    )

    def overrides(self) -> dict[str, int]:
        return {
            key: value
            for key, value in self.model_dump(exclude_none=True).items()
            if isinstance(value, int)
        }

    def within_defaults(self, settings: Settings) -> bool:
        return all(
            value <= getattr(settings, key) for key, value in self.overrides().items()
        )

    def effective(self, settings: Settings) -> Settings:
        # Clamp stored overrides if a later deployment configuration lowers defaults.
        return settings.model_copy(
            update={
                key: min(value, getattr(settings, key))
                for key, value in self.overrides().items()
            }
        )
