import os
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    app_name: str = "zhiyuan-ai-service"
    port: int = 8008

    # Isolated Zhiyuan PostgreSQL (pgvector)
    pg_host: str = "localhost"
    pg_port: int = 5433
    pg_db: str = "zhiyuan_rag"
    pg_user: str = "zhiyuan"
    pg_password: str = "zhiyuan_password"

    # Isolated Zhiyuan Redis
    redis_host: str = "localhost"
    redis_port: int = 6380

    # Isolated Zhiyuan RabbitMQ (with DLX)
    rabbit_host: str = "localhost"
    rabbit_port: int = 5673
    rabbit_user: str = "zhiyuan"
    rabbit_password: str = "zhiyuan_password"
    rabbit_exchange: str = "zhiyuan.rag.exchange"
    rabbit_dlx: str = "zhiyuan.rag.dlx"
    rabbit_queue: str = "zhiyuan.rag.sync.v2.queue"
    rabbit_dlq: str = "zhiyuan.rag.sync.dlq"

    # DeepSeek API (reads DEEPSEEK_API_KEY from environment)
    deepseek_api_key: str = os.getenv("DEEPSEEK_API_KEY", "")
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"

    # Embedding config (512-dim BGE-small-zh-v1.5)
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    embedding_dim: int = 512
    use_fastembed: bool = True

    # Retrieval & Refusal tuning
    rrf_k: int = 60
    window_radius: int = 2
    current_lesson_boost: float = 1.40
    current_course_boost: float = 1.12
    private_note_boost: float = 1.25
    min_vector_similarity: float = 0.46
    min_keyword_score: float = 0.04

    # Rate Limit & Daily Token Quota
    rate_limit_per_minute: int = 20
    daily_token_limit: int = 60000

    @property
    def pg_dsn(self) -> str:
        return (
            f"postgresql://{self.pg_user}:{self.pg_password}"
            f"@{self.pg_host}:{self.pg_port}/{self.pg_db}"
        )


settings = Settings()
