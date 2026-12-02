"""Application settings, read from environment variables (or a .env file)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Storage and queue
    database_url: str = "sqlite:///./repolens.db"
    redis_url: str = "redis://localhost:6379/0"
    # "inline" runs jobs in a background thread inside the API process (local dev, tests).
    # "rq" sends jobs to Redis for the separate worker process (production).
    queue_mode: Literal["inline", "rq"] = "inline"
    queue_name: str = "repolens"
    workdir: str = "./.data/work"

    # LLM: any OpenAI-compatible chat completions API (OpenAI, Gemini, Groq, OpenRouter, Ollama...).
    # "fake" is a deterministic offline provider used by tests and demos without an API key.
    llm_provider: Literal["openai", "fake"] = "fake"
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model_fast: str = "gpt-4o-mini"  # file-level summaries
    llm_model_strong: str = "gpt-4o-mini"  # repo overview, Q&A, PR review
    llm_json_mode: bool = True  # send response_format=json_object when JSON is expected
    llm_timeout_s: float = 90.0
    price_input_per_1m: float = 0.15  # USD per 1M input tokens, for cost tracking
    price_output_per_1m: float = 0.60  # USD per 1M output tokens

    # Indexing limits
    max_repo_files: int = 2000
    max_file_bytes: int = 200_000
    excerpt_bytes: int = 16_000
    summary_concurrency: int = 4
    summary_code_lines: int = 300

    # Guardrails for a public demo
    daily_spend_cap_usd: float = 2.0
    rate_limit_per_minute: int = 20

    # GitHub
    github_git_url: str = "https://github.com"
    github_api_url: str = "https://api.github.com"
    github_token: str = ""  # optional personal access token (private repos, posting reviews)
    github_app_id: str = ""
    github_app_private_key: str = ""  # PEM text, or a path to the .pem file
    github_webhook_secret: str = ""
    allow_local_repos: bool = False  # allow file:// URLs (tests and offline demos only)

    # PR review agent
    post_reviews: bool = True  # post comments to GitHub when credentials exist
    review_max_tool_calls: int = 6
    review_max_rounds: int = 3
    review_token_budget: int = 60_000
    review_max_comments: int = 10
    review_min_confidence: float = 0.6
    review_max_patch_lines: int = 400

    cors_origins: str = "http://localhost:3000"

    @field_validator("database_url")
    @classmethod
    def _psycopg_driver(cls, url: str) -> str:
        # Hosted Postgres (Neon, Render, Railway, Supabase) gives postgres:// or postgresql:// URLs;
        # SQLAlchemy needs the driver named to use psycopg 3.
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix):]
        return url

    @property
    def private_key_pem(self) -> str:
        key = self.github_app_private_key.strip()
        if key and not key.startswith("-----") and Path(key).is_file():
            return Path(key).read_text()
        return key.replace("\\n", "\n")


@lru_cache
def get_settings() -> Settings:
    return Settings()
