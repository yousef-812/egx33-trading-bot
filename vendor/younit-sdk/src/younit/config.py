"""Configuration for the EFG API SDK.

All settings can be provided via constructor arguments or environment variables.
Credentials use ``TRADING_ID`` and ``API_KEY``. Other settings use ``EFG_``.

Example::

    # From environment (e.g. in a .env file or shell):
    # TRADING_ID=your-trading-id
    # API_KEY=your-api-key
    # EFG_SIMULATION=false

    from younit.config import Settings

    settings = Settings()  # reads from env

    # Or override explicitly:
    settings = Settings(
        trading_id="...",
        api_key="...",
    )
"""

from __future__ import annotations

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Confirmed production hosts. Hardcoded intentionally — no longer configurable
# via env var or public constructor argument. For internal/staging use only,
# Client accepts an undocumented `_base_url_override` constructor kwarg.
_BASE_URL = "https://tradingapis.efghermesone.com"
_TOKEN_URL = f"{_BASE_URL}/api/public-keys/token"
_STREAMING_URL = "https://iengine138.hermesonline.com/"

SIMULATION_AND_PAPER_MESSAGE = (
    "EFG_SIMULATION and EFG_PAPER_TRADING cannot both be true. Use paper trading to "
    "practise strategies, or simulation to test the order path, not both."
)


class Settings(BaseSettings):
    """EFG API client configuration.

    Credentials use unprefixed environment variables; other fields use ``EFG_``.
    Constructor arguments take precedence over environment variables.
    """

    model_config = SettingsConfigDict(
        env_prefix="EFG_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
        hide_input_in_errors=True,
    )

    # --- Required credentials ---

    trading_id: str = Field(
        ...,
        validation_alias="TRADING_ID",
        repr=False,
        description="Trading identifier issued by the trading provider. Set TRADING_ID.",
    )
    api_key: SecretStr = Field(
        ...,
        validation_alias="API_KEY",
        repr=False,
        description="Public-key authentication secret. Set API_KEY.",
    )

    # --- Behaviour ---

    simulation: bool = Field(
        default=False,
        description=(
            "When True, sends X-Server-Select: simulation on all requests. "
            "Set EFG_SIMULATION=true. "
            "Streaming is not affected: it always connects to the production streaming host."
        ),
    )
    company_code: str = Field(
        default="003",
        description=(
            "Sets the x-company-code header on all requests. "
            "Set EFG_COMPANY_CODE."
        ),
    )
    accept_language: str = Field(
        default="en",
        description="Sets Accept-Language header. 'en' or 'ar'. Set EFG_ACCEPT_LANGUAGE.",
    )
    api_version: str = Field(
        default="1.0",
        description="Sets x-api-version header. Set EFG_API_VERSION.",
    )

    # --- HTTP ---

    timeout_seconds: float = Field(
        default=30.0,
        description="HTTP request timeout in seconds. Set EFG_TIMEOUT_SECONDS.",
        gt=0,
    )

    # --- Logging ---

    log_level: str = Field(
        default="INFO",
        description="Logging level. Set EFG_LOG_LEVEL.",
    )
    debug: bool = Field(
        default=False,
        description=(
            "Enable verbose debug logging. Tokens are still redacted. Set EFG_DEBUG=true."
        ),
    )

    # --- Market defaults ---

    # 1 = EGX (Egypt Stock Exchange). Methods that take market_id default to it.
    default_market_id: int = Field(
        default=1,
        description=(
            "Default market identifier. 1 = EGX (Egypt Stock Exchange). Set EFG_DEFAULT_MARKET_ID."
        ),
        gt=0,
    )
    # Markets whose tickers are resolved by symbol (quote("HBCO"), buy("COMI"), ...).
    # default_market_id is always loaded first, even if not listed here.
    symbol_market_ids: tuple[int, ...] = Field(
        default=(1, 18),
        description=(
            "Markets loaded into the symbol cache. 1 = EGX, 18 = NILEX. "
            "Set EFG_SYMBOL_MARKET_IDS as a JSON list, e.g. [1, 18]."
        ),
    )

    # --- Streaming ---

    streaming_adapter: str = Field(
        default="PROXY_MarketBeat",
        description="Lightstreamer adapter for market data streams. Set EFG_STREAMING_ADAPTER.",
    )
    streaming_adapter_trading: str = Field(
        default="PROXY_MarketBeatTrading",
        description=(
            "Lightstreamer adapter for the ActiveOrders stream. Set EFG_STREAMING_ADAPTER_TRADING."
        ),
    )

    # --- Paper trading ---

    paper_trading: bool = Field(
        default=False,
        description=(
            "When True, orders and account data are simulated locally with a paper "
            "account; market data stays live and no order is ever sent. "
            "Set EFG_PAPER_TRADING=true."
        ),
    )
    paper_cash: float = Field(
        default=500_000.0,
        gt=0,
        description="Starting cash in EGP for a new paper account. Set EFG_PAPER_CASH.",
    )

    @field_validator("trading_id", "api_key", mode="before")
    @classmethod
    def validate_credentials(cls, value: object) -> object:
        """Reject empty credentials without including their values in errors."""
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("Credential must be a non-empty string.")
        return value

    @field_validator("accept_language")
    @classmethod
    def validate_language(cls, v: str) -> str:
        """Validate that the language is one of the supported values."""
        if v not in ("en", "ar"):
            raise ValueError(f"accept_language must be 'en' or 'ar', got {v!r}")
        return v

    @field_validator("symbol_market_ids")
    @classmethod
    def validate_symbol_market_ids(cls, v: tuple[int, ...]) -> tuple[int, ...]:
        """Require at least one positive market id; drop duplicates, keep order."""
        if not v or any(mid <= 0 for mid in v):
            raise ValueError("symbol_market_ids must be a non-empty list of positive integers")
        return tuple(dict.fromkeys(v))

    @model_validator(mode="after")
    def validate_test_modes(self) -> Settings:
        """Refuse simulation and paper trading together (environment or constructor)."""
        if self.simulation and self.paper_trading:
            raise ValueError(SIMULATION_AND_PAPER_MESSAGE)
        return self

    @property
    def server_select_header(self) -> str:
        """Return the X-Server-Select header value."""
        return "simulation" if self.simulation else "real"
