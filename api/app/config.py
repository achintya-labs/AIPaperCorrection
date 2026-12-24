from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://grader:grader@localhost:5432/grader"
    storage_dir: str = "./storage"
    # Empty = local folder STORAGE_DIR. Else an fsspec URL: file:///path or s3://bucket/prefix (s3 needs the optional s3fs extra).
    storage_url: str = ""
    max_upload_mb: int = 100

    cors_origins: str = "http://localhost:4321"

    grader_provider: str = "claude_cli"
    claude_model: str = "claude-sonnet-5-5"
    claude_split_model: str = ""
    # How much of each page's top the auto-split shows Claude (0.1 to 1.0). The roll number is normally near the
    # top; raise it (up to 1) if your papers put it lower. Taller crops mean fewer pages per image.
    split_top_fraction: float = Field(0.4, ge=0.1, le=1.0)
    # Cheaper grading (EXPERIMENTAL_OPTIMISATION, on unless set to false): all pages in one message instead of one Read call each,
    # no page transcription, a short prompt and the output format passed as a JSON schema. Applies to the Claude CLI providers.
    experimental_optimisation: bool = True
    grader_timeout_seconds: int = 600
    grader_max_attempts: int = 2
    claude_bin: str = "claude"
    # --bare needs ANTHROPIC_API_KEY (no OAuth/keychain); turn on in containers.
    claude_bare: bool = False
    # Dedicated `claude` container (GRADER_PROVIDER=claude_runner)
    claude_runner_url: str = ""
    claude_runner_token: str = ""
    claude_runner_concurrency: int = 2
    claude_runner_max_request_mb: int = 300
    render_dpi: int = 150
    # Clean up the page images sent to Claude (grayscale, deskew, contrast, downscale). The stored review images are never changed.
    image_preprocess: bool = False
    image_max_edge: int = 2000  # longest edge in px for the images sent to Claude; 0 = no limit (only used with IMAGE_PREPROCESS)
    worker_concurrency: int = 2
    job_poll_seconds: float = 2.0
    log_format: str = "text"  # "json" for one JSON object per line

    # Identity comes from Tinyauth (the visitor's session cookie is checked against it, see app/auth/identity.py); LDAP decides who
    # is enrolled and as what, from group membership. The users table is only a cache.
    tinyauth_url: str = "http://tinyauth:3000"
    # Extra domains each have their own Tinyauth: "host=url,host2=url2" (run.sh writes this). Others use tinyauth_url.
    tinyauth_instances: str = ""
    tinyauth_cache_seconds: float = 5.0
    ldap_url: str = "ldap://lldap:3890"
    ldap_base_dn: str = "dc=example,dc=com"
    ldap_bind_dn: str = ""  # a read-only account, e.g. uid=tinyauth_observer,ou=people,<base dn>
    ldap_bind_password: str = ""
    ldap_people_ou: str = "ou=people"
    ldap_groups_ou: str = "ou=groups"
    ldap_admin_group: str = "papergrader_admins"
    ldap_ta_group: str = "papergrader_tas"
    ldap_cache_seconds: int = 30
    # People may change their own LDAP password on the Account page (PASSWORD_CHANGE_ENABLED=false turns it off; they then use LLDAP).
    password_change_enabled: bool = True

    bootstrap_admin_email: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
