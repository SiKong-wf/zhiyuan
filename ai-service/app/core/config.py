import os
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    app_name: str = "zhiyuan-ai-service"
    port: int = 8008

    # Isolated Zhiyuan PostgreSQL (pgvector) — defaults to least-privilege zhiyuan_ai_rw role
    pg_host: str = "localhost"
    pg_port: int = 5433
    pg_db: str = "zhiyuan_rag"
    pg_user: str = "zhiyuan_ai_rw"
    pg_password: str = "zhiyuan_ai_pass"
    pg_pool_max_size: int = 8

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

    # Shared JWT HS256 secret (must match Java backend JWT_SECRET)
    jwt_secret: str = "zhiyuan-dev-only-jwt-secret-change-me-in-production-32bytes!"
    cors_allowed_origins: str = (
        "http://localhost:5178,http://127.0.0.1:5178,"
        "http://localhost:5173,http://127.0.0.1:5173"
    )

    # DeepSeek API (reads DEEPSEEK_API_KEY from environment)
    deepseek_api_key: str = os.getenv("DEEPSEEK_API_KEY", "")
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    judge_model: str = ""

    # Embedding config (512-dim BGE-small-zh-v1.5)
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    embedding_dim: int = 512
    chunk_version: str = "v2"
    use_fastembed: bool = True
    allow_hash_fallback: bool = False

    # Cross-Encoder Reranker config (INT8 ONNX BGE-Reranker-v2-M3)
    reranker_model: str = "BAAI/bge-reranker-v2-m3-int8"
    use_reranker: bool = True
    rerank_policy: str = "conditional"  # full | top_n | conditional | off
    adaptive_rerank: bool = True
    adaptive_rerank_limit: int = 5
    rerank_margin_threshold: float = 0.0025
    rerank_top_n: int = 15
    rerank_boost_threshold: float = 0.35
    min_rerank_score: float = 0.25

    # Retrieval & Refusal tuning
    rrf_k: int = 60
    window_radius: int = 2
    current_lesson_boost: float = 1.15
    current_course_boost: float = 1.05
    private_note_boost: float = 1.10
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

    @property
    def allowed_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]


settings = Settings()
