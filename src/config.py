import os
from pydantic_settings import BaseSettings, SettingsConfigDict
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

class Settings(BaseSettings):
    PROJECT_NAME: str = "EFL Global IDP API"
    VERSION: str = "1.3.0"

    # Database
    DATABASE_URL: str = os.getenv("DATABASE_URL", "postgresql://user:password@localhost:5432/efl_idp")
    
    # Redis
    REDIS_URL: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")

    # Azure Credentials (Placeholders or Env Vars)
    AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT: str = os.getenv("AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT", "")
    AZURE_DOCUMENT_INTELLIGENCE_KEY: str = os.getenv("AZURE_DOCUMENT_INTELLIGENCE_KEY", "")

    # Layer 3 OCR (v1.3.0): Azure model used for the GRN / Delivery Note page and
    # the max number of pages sent to Azure per gate pass (cost control).
    # Without an endpoint + key the scanner's own text layer is used instead.
    AZURE_OCR_MODEL: str = os.getenv("AZURE_OCR_MODEL", "prebuilt-read")
    OCR_MAX_PAGES: int = int(os.getenv("OCR_MAX_PAGES", "2"))
    # Free local OCR (RapidOCR, vendor/ folder) for image-only scans when Azure is
    # not configured: max pages OCR-ed per gate pass while looking for the GRN / DN.
    LOCAL_OCR_MAX_PAGES: int = int(os.getenv("LOCAL_OCR_MAX_PAGES", "4"))
    BASE_DIR: Path = BASE_DIR

    AZURE_STORAGE_CONNECTION_STRING: str = os.getenv("AZURE_STORAGE_CONNECTION_STRING", "")
    
    # LLM Settings
    GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
    LLM_MODEL: str = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")

    # Authentication & Security
    JWT_SECRET_KEY: str = os.getenv("JWT_SECRET_KEY", "efl-global-idp-secret-key-2026-production")
    JWT_ALGORITHM: str = os.getenv("JWT_ALGORITHM", "HS256")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "10080"))  # 7 days
    MACHINE_API_KEY: str = os.getenv("MACHINE_API_KEY", "dummy-jwt-token")
    ADMIN_DEFAULT_EMAIL: str = os.getenv("ADMIN_DEFAULT_EMAIL", "idp@gmail.com")
    ADMIN_DEFAULT_PASSWORD: str = os.getenv("ADMIN_DEFAULT_PASSWORD", "Idp@#14")

    # Multi-Warehouse reporting: local timezone offset (minutes from UTC) used
    # for month-by-month boundaries.  Default 330 = Sri Lanka (UTC+05:30).
    REPORT_TZ_OFFSET_MINUTES: int = int(os.getenv("REPORT_TZ_OFFSET_MINUTES", "330"))

    # Storage Paths
    SCANNER_INPUT_DIR: Path = BASE_DIR / "data" / "scanner_input"
    EFL_DOCUMENTS_DIR: Path = BASE_DIR / "data" / "efl_documents"
    # POD (Proof of Delivery): scans that contain ONLY signed delivery notes (no gate pass page)
    POD_DOCUMENTS_DIR: Path = BASE_DIR / "data" / "pod_documents"
    # Pages OCR-ed (at most) while reading the 4 POD header fields
    POD_OCR_MAX_PAGES: int = int(os.getenv("POD_OCR_MAX_PAGES", "3"))

    # Driver POD upload (mobile link for container drivers, admin approves / declines)
    #   driver_pod_documents/{Pending|Approved|Declined}/YYYY/MM/DD/DRV-.../
    DRIVER_POD_DIR: Path = BASE_DIR / "data" / "driver_pod_documents"
    # Secret key in the driver link (/driver?k=...).  Empty -> generated once and
    # stored in DRIVER_POD_DIR/.driver_link_key (admin can regenerate it).
    DRIVER_LINK_KEY: str = os.getenv("DRIVER_LINK_KEY", "")
    # Public address used when showing the driver link, e.g. https://130.61.243.161.sslip.io
    # (Safari only opens domain links over HTTPS). Empty = use the address the admin opened.
    PUBLIC_BASE_URL: str = os.getenv("PUBLIC_BASE_URL", "")
    DRIVER_MAX_FILES: int = int(os.getenv("DRIVER_MAX_FILES", "20"))
    DRIVER_MAX_FILE_MB: int = int(os.getenv("DRIVER_MAX_FILE_MB", "15"))
    DRIVER_UPLOADS_PER_HOUR: int = int(os.getenv("DRIVER_UPLOADS_PER_HOUR", "60"))

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

settings = Settings()

# Ensure directories exist
settings.SCANNER_INPUT_DIR.mkdir(parents=True, exist_ok=True)
settings.EFL_DOCUMENTS_DIR.mkdir(parents=True, exist_ok=True)
settings.POD_DOCUMENTS_DIR.mkdir(parents=True, exist_ok=True)
settings.DRIVER_POD_DIR.mkdir(parents=True, exist_ok=True)
