from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="PITCHFORGE_", extra="ignore"
    )

    # --- LLM ---------------------------------------------------------------
    # Leave both keys empty to run entirely offline with the heuristic fallback
    # extractor (useful for demos and for every test in this repo).
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    # Force a provider explicitly: "anthropic" | "openai" | "heuristic".
    # Leave blank to auto-pick — anthropic wins if both keys are set, then
    # openai, then heuristic.
    llm_provider: str = ""
    llm_model: str = "claude-sonnet-4-5"
    openai_model: str = "gpt-4o-mini"
    # Reasoning-family OpenAI models reject function tools unless this is explicitly
    # "none"; set to "" to omit it for older models that 400 on an unknown parameter.
    openai_reasoning_effort: str = "none"
    llm_max_tokens: int = 4000
    llm_timeout_s: float = 90.0

    # --- Scraping ----------------------------------------------------------
    user_agent: str = (
        "PitchForgeBot/0.1 (+https://pathos.example/pitchforge; PR lead research)"
    )
    fetch_timeout_s: float = 10.0
    max_pages: int = 7
    respect_robots: bool = True
    # Below this many extracted characters we refuse to guess and return LOW_DATA.
    min_chars_for_profile: int = 400
    thin_chars_threshold: int = 1500

    # --- Coverage ----------------------------------------------------------
    gdelt_timespan: str = "3m"
    gdelt_max_records: int = 75
    # GDELT rate-limits per IP and returns 429 rather than queueing. Requests
    # are serialised process-wide with at least this gap between them.
    gdelt_min_interval_s: float = 5.0
    gdelt_max_retries: int = 1
    # After a 429, stop asking GDELT for this long — later queries would be rate limited too.
    gdelt_cooldown_s: float = 300.0
    coverage_timeout_s: float = 20.0
    enable_google_news: bool = True
    # Google News is locale-specific. A UK company searched with US settings
    # comes back with Michigan local papers.
    google_news_language: str = "en"
    google_news_country: str = "GB"

    # --- Verdict rule ------------------------------------------------------
    # More than this many existing articles and the story is already told.
    max_articles_for_maybe: int = 3

    # --- Hooks (Task 2) ----------------------------------------------------
    # A story older than this is not "timely" any more.
    hook_window_days: int = 14
    # How many recent articles to show the model in one go.
    hook_shortlist_size: int = 12
    max_hooks: int = 3
    # Only look for hooks when the lead is worth pitching.
    hook_labels: str = "PITCH,MAYBE"

    # --- Pitch (Task 3) ----------------------------------------------------
    # write -> critique -> revise. Three rounds is enough; past that the model
    # is rewording rather than fixing.
    max_pitch_rounds: int = 3

    # --- Storage -----------------------------------------------------------
    database_url: str = "sqlite:///./pitchforge.db"


@lru_cache
def get_settings() -> Settings:
    return Settings()
