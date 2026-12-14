import re

from pydantic_settings import BaseSettings
from pydantic import Field

class Settings(BaseSettings):
    DB_USER: str = Field(..., env="DB_USER")
    DB_PASSWORD: str = Field(..., env="DB_PASSWORD")
    DB_HOST: str = Field(..., env="DB_HOST")
    DB_PORT: int = Field(..., env="DB_PORT")
    DB_NAME: str = Field(..., env="DB_NAME")

    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480

    # Q18: persistent log file (logs/app.log, 5MB x5 rotation). Console
    # logging is ALWAYS on regardless; this flag only adds the file.
    # Flip to true in .env + restart uvicorn to activate.
    FILE_LOGGING: bool = Field(default=False, env="FILE_LOGGING")

    # Swagger / API docs toggle. When false (the secure default), /docs,
    # /redoc and /openapi.json all return 404 so the API surface is hidden
    # in production. Set ENABLE_DOCS=true in .env for local development, then
    # restart uvicorn — FastAPI reads the docs URLs once at startup.
    ENABLE_DOCS: bool = Field(default=False, env="ENABLE_DOCS")

    # Co Packer Feature
    COPACKER_FEATURE_ENABLED: bool = Field(default=True, env="COPACKER_FEATURE_ENABLED")
    COPACKER_IMAGE_PATH: str = Field(default="/copacker_images", env="COPACKER_IMAGE_PATH")
    # Largest Co-Packer photo accepted, in MB (VAPT fix, 1 Dec 2026). Also cap uploads in nginx
    # (client_max_body_size) so a huge file is refused before it reaches the app.
    COPACKER_MAX_IMAGE_MB: int = Field(default=10, env="COPACKER_MAX_IMAGE_MB")

    # IBM WatsonX OCR
    WATSONX_MODEL: str = Field(default="meta-llama/llama-4-maverick-17b-128e-instruct-fp8", env="WATSONX_MODEL")
    IBM_API_KEY: str = Field(default="placeholder", env="IBM_API_KEY")
    IBM_SERVICE_URL: str = Field(default="placeholder", env="IBM_SERVICE_URL")
    IBM_PROJECT_ID: str = Field(default="placeholder", env="IBM_PROJECT_ID")

    # Co Packer field editing toggle
    ENABLE_FIELD_EDIT: bool = Field(default=False, env="ENABLE_FIELD_EDIT")

    # RPA dashboards — separate RPA_Automation database
    RPA_DB_HOST: str = Field(default="localhost", env="RPA_DB_HOST")
    RPA_DB_PORT: int = Field(default=5432, env="RPA_DB_PORT")
    RPA_DB_NAME: str = Field(default="RPA_Automation", env="RPA_DB_NAME")
    RPA_DB_USER: str = Field(default="postgres", env="RPA_DB_USER")
    RPA_DB_PASSWORD: str = Field(default="", env="RPA_DB_PASSWORD")

    # Vehicle/Load dashboard — separate Bisleri_dashboard database. Holds
    # read-only copies of source data plus pre-computed summary tables
    # (vehicle_load_summary, document_tat_summary, etc.). Ported from the
    # standalone Streamlit dashboard's Load_management ETL scripts.
    HISTORICAL_DB_HOST: str = Field(default="localhost", env="HISTORICAL_DB_HOST")
    HISTORICAL_DB_PORT: int = Field(default=5432, env="HISTORICAL_DB_PORT")
    HISTORICAL_DB_NAME: str = Field(default="Bisleri_dashboard", env="HISTORICAL_DB_NAME")
    HISTORICAL_DB_USER: str = Field(default="postgres", env="HISTORICAL_DB_USER")
    HISTORICAL_DB_PASSWORD: str = Field(default="", env="HISTORICAL_DB_PASSWORD")

    # Bisleri Ecosystem sync — this app's own DB_* settings point at
    # bisleri_ecosystem (read-write, what this app actually runs against).
    # ECOSYSTEM_SOURCE_DB_* points at the live, currently-in-production
    # Bisleri_01 database, which this job only ever reads from — see
    # app/ecosystem_sync/connections.py for the enforced-read-only connection.
    ECOSYSTEM_SOURCE_DB_HOST: str = Field(default="localhost", env="ECOSYSTEM_SOURCE_DB_HOST")
    ECOSYSTEM_SOURCE_DB_PORT: int = Field(default=5432, env="ECOSYSTEM_SOURCE_DB_PORT")
    ECOSYSTEM_SOURCE_DB_NAME: str = Field(default="bisleri_01", env="ECOSYSTEM_SOURCE_DB_NAME")
    ECOSYSTEM_SOURCE_DB_USER: str = Field(default="postgres", env="ECOSYSTEM_SOURCE_DB_USER")
    ECOSYSTEM_SOURCE_DB_PASSWORD: str = Field(default="", env="ECOSYSTEM_SOURCE_DB_PASSWORD")

    # Which tables the 12-hourly copy from Bisleri_01 refreshes (app/ecosystem_sync/
    # incremental_sync.py). Default true keeps the old behaviour (Development). In
    # Production set insights_data and raw_materials_data to false once the new app is
    # live: it owns those tables now, and the copy would otherwise write the Bisleri_01
    # version over entries edited here within the last 48 hours. document_data stays true
    # until the mfabric feed is repointed into bisleri_ecosystem.
    ECOSYSTEM_SYNC_DOCUMENT_DATA: bool = Field(default=True, env="ECOSYSTEM_SYNC_DOCUMENT_DATA")
    ECOSYSTEM_SYNC_INSIGHTS_DATA: bool = Field(default=True, env="ECOSYSTEM_SYNC_INSIGHTS_DATA")
    ECOSYSTEM_SYNC_RAW_MATERIALS_DATA: bool = Field(default=True, env="ECOSYSTEM_SYNC_RAW_MATERIALS_DATA")

    # Temporary toggle for the dashboard ETL's Stage 1 source (see
    # app/dashboard/etl/connections.py). The mfabric_* tables in Bisleri_01
    # are a rolling ~7-day pipeline (flushed/refreshed by an external
    # process), not accumulated history — bisleri_ecosystem doesn't have a
    # live feed for them yet. True (default) = read Stage 1's mfabric_*/
    # insights_data source straight from Bisleri_01, same as before this
    # migration work started. False = read from bisleri_ecosystem instead.
    # Flip to False once a real mfabric feed lands in bisleri_ecosystem, or
    # once bisleri_ecosystem is trusted as the production source of truth.
    DASHBOARD_SOURCE_IS_BISLERI01: bool = Field(default=True, env="DASHBOARD_SOURCE_IS_BISLERI01")

    # Microsoft Fabric Lakehouse SQL analytics endpoint — read-only source
    # for the gate pass Vendor/Customer/Fixed Asset masters. Auth is via an
    # Azure AD App Registration (service principal), token-based — see
    # app/fabric_sync/connections.py. FABRIC_CUSTOMER_TABLE is configurable
    # since the exact schema-qualified name wasn't confirmed up front.
    FABRIC_SQL_ENDPOINT_1: str = Field(default="", env="FABRIC_SQL_ENDPOINT_1")
    FABRIC_LAKEHOUSE_1: str = Field(default="", env="FABRIC_LAKEHOUSE_1")
    FABRIC_CLIENT_ID: str = Field(default="", env="FABRIC_CLIENT_ID")
    FABRIC_TENANT_ID: str = Field(default="", env="FABRIC_TENANT_ID")
    FABRIC_CLIENT_SECRET: str = Field(default="", env="FABRIC_CLIENT_SECRET")
    FABRIC_CUSTOMER_TABLE: str = Field(default="Customer_R2_qvd", env="FABRIC_CUSTOMER_TABLE")

    # Second Fabric Lakehouse (FABRIC_SQL_ENDPOINT_2/FABRIC_LAKEHOUSE_2) — raw ERP
    # tables (Vendor, Fixed Asset), same App Registration/service principal
    # as FABRIC_SQL_ENDPOINT_1/FABRIC_LAKEHOUSE_1 above, different server + DB.
    FABRIC_SQL_ENDPOINT_2: str = Field(default="", env="FABRIC_SQL_ENDPOINT_2")
    FABRIC_LAKEHOUSE_2: str = Field(default="", env="FABRIC_LAKEHOUSE_2")
    FABRIC_VENDOR_TABLE: str = Field(default="vendtable", env="FABRIC_VENDOR_TABLE")
    FABRIC_PARTY_TABLE: str = Field(default="dirpartytable", env="FABRIC_PARTY_TABLE")
    FABRIC_ADDRESS_TABLE: str = Field(default="logisticspostaladdress", env="FABRIC_ADDRESS_TABLE")
    FABRIC_ASSET_TABLE: str = Field(default="assettable", env="FABRIC_ASSET_TABLE")
    FABRIC_ITEMS_TABLE: str = Field(default="Inventtable", env="FABRIC_ITEMS_TABLE")

    # Active Directory (AD) authentication — currently only used by the
    # standalone connectivity test (scripts/test_ad_connection.py), not yet
    # wired into the login flow. Declared here so the app doesn't fail to
    # start when these keys are present in .env.
    AD_SERVER: str = Field(default="", env="AD_SERVER")
    AD_PORT: int = Field(default=636, env="AD_PORT")
    AD_USE_SSL: bool = Field(default=True, env="AD_USE_SSL")
    AD_BIND_USER: str = Field(default="", env="AD_BIND_USER")
    AD_BIND_PASSWORD: str = Field(default="", env="AD_BIND_PASSWORD")
    AD_DOMAIN: str = Field(default="", env="AD_DOMAIN")

    # Dormant-account alert email (26 Nov 2026) — Microsoft Entra app
    # registration with the Graph "Mail.Send" application permission.
    # Leave blank to keep alerts in the app only. The secret lives ONLY here
    # in .env — never in the database, the app screens or chat.
    # Password policy (27 Nov 2026). false = only RECORD who needs a new
    # password (Users list / Excel); true = users whose password breaks the
    # rule must set a new one before using the app. Old-format (Bisleri_01)
    # passwords always get the "Set a new password" page, whatever this says.
    ENFORCE_PASSWORD_POLICY: bool = Field(default=False, env="ENFORCE_PASSWORD_POLICY")
    # Login lockout (VAPT fix, 1 Dec 2026): after LOGIN_LOCKOUT_ATTEMPTS wrong passwords for
    # one username within LOGIN_LOCKOUT_MINUTES, that username is refused for the rest of the
    # window. It unlocks by itself - the account is never disabled. 0 attempts = switched off.
    LOGIN_LOCKOUT_ATTEMPTS: int = Field(default=5, env="LOGIN_LOCKOUT_ATTEMPTS")
    LOGIN_LOCKOUT_MINUTES: int = Field(default=15, env="LOGIN_LOCKOUT_MINUTES")
    # Sessions started on a mobile phone (audit point 5, Dec 2026): signed out after
    # MOBILE_IDLE_MINUTES without use and after MOBILE_SESSION_MAX_MINUTES at most.
    MOBILE_IDLE_MINUTES: int = Field(default=30, env="MOBILE_IDLE_MINUTES")
    MOBILE_SESSION_MAX_MINUTES: int = Field(default=120, env="MOBILE_SESSION_MAX_MINUTES")

    # Documents (27 Nov 2026): folders holding the PDFs listed in the app.
    # Process Solution Documents = IT Admin only; User Guides = every user.
    PSD_FOLDER: str = Field(default="", env="PSD_FOLDER")
    GUIDES_FOLDER: str = Field(default="", env="GUIDES_FOLDER")

    # Browser addresses allowed to call the API (CORS), comma separated, e.g.
    #   https://opshub.bisleri.com:19000
    # Production: ONLY the final https address (Nginx serves the web app and /api from it).
    # Development: the localhost addresses. A wildcard (*) is refused - the API uses
    # credentials. Nothing set = localhost addresses only (never a wide-open list).
    CORS_ORIGINS: str = Field(
        default="http://localhost:9001,http://127.0.0.1:9001,http://localhost:8081,http://127.0.0.1:8081,"
                "http://localhost:8082,http://127.0.0.1:8082",
        env="CORS_ORIGINS",
    )

    GRAPH_TENANT_ID: str = Field(default="", env="GRAPH_TENANT_ID")
    GRAPH_CLIENT_ID: str = Field(default="", env="GRAPH_CLIENT_ID")
    GRAPH_CLIENT_SECRET: str = Field(default="", env="GRAPH_CLIENT_SECRET")
    ALERT_SENDER_MAILBOX: str = Field(default="", env="ALERT_SENDER_MAILBOX")

    @property
    def cors_origin_list(self) -> list:
        return parse_cors_origins(self.CORS_ORIGINS)

    class Config:
        env_file = ".env"


def parse_cors_origins(raw: str) -> list:
    """'a, b/' -> ['a', 'b']. Each entry must be http(s)://host[:port]; a wildcard is refused."""
    out = []
    for part in (raw or "").split(","):
        o = part.strip().rstrip("/")
        if not o:
            continue
        if o == "*" or "*" in o:
            raise ValueError("CORS_ORIGINS must list exact addresses, not a wildcard")
        if not re.fullmatch(r"https?://[A-Za-z0-9.\-]+(:\d{1,5})?", o):
            raise ValueError(f"CORS_ORIGINS entry '{o}' must look like https://host or https://host:port")
        if o not in out:
            out.append(o)
    return out


settings = Settings()
