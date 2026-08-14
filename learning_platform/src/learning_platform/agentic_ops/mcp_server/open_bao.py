import os
import hvac
from sqlalchemy.engine import URL

# docker manifest for mcp server
# mcp_server:
#     build: .
#     environment:
#       - BAO_ADDR=http://openbao:8250
#       - BAO_ROLE_ID=a1b2c3d4-e5f6-...   # Your Role ID
#       - BAO_SECRET_ID=x9y8z7w6-v5u4-... # Your Secret ID
#


def get_openbao_client() -> hvac.Client:
    client = hvac.Client(url=os.getenv("BAO_ADDR", "http://localhost:8201"))

    role_id = os.getenv("BAO_ROLE_ID")
    secret_id = os.getenv("BAO_SECRET_ID")

    # Authenticate via AppRole to obtain a short-lived token dynamically
    login_response = client.auth.approle.login(role_id=role_id, secret_id=secret_id)

    # hvac now holds the short-lived authenticated token internally
    return client


def get_db_url() -> URL:
    client = get_openbao_client()

    # Read database credentials allowed by 'backend-policy'
    secret = client.secrets.kv.v2.read_secret_version(mount_point="secret", path="database")
    db_password = secret["data"]["data"]["password"]

    return URL.create(
        drivername="postgresql+asyncpg",
        username=os.getenv("DB_USER", "postgres"),
        host=os.getenv("DB_HOST", "postgres"),
        port=5432,
        database="main_db",
        password=db_password,
    )


def get_effective_db_url() -> str:
    """Return a DB URL string — vault if configured, else DATABASE_URL env.

    Vault is used only when BAO_ADDR and credentials are present; otherwise
    falls back to DATABASE_URL for local dev / testing.
    """
    bao_addr = os.getenv("BAO_ADDR")
    role_id = os.getenv("BAO_ROLE_ID")
    secret_id = os.getenv("BAO_SECRET_ID")
    database_url = os.getenv(
        "DATABASE_URL",
        "postgresql+asyncpg://postgres_user:secure_password_here@localhost:5433/learning_platform_testing",
    )
    if bao_addr and role_id and secret_id:
        try:
            return str(get_db_url())
        except Exception:
            # Vault unavailable — fall back to DATABASE_URL
            return database_url
    return database_url


## Legacy top-level Vault login removed — use get_db_url() / get_openbao_client() instead.
## Previously this module executed hvac login at import time, breaking testability.
