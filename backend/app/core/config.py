from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', extra='ignore')

    environment: str = 'development'
    database_url: str = 'postgresql+psycopg://site:site@127.0.0.1:54330/site'
    # Connections of one process (PostgreSQL only) and how long a request waits for one.
    db_pool_size: int = 10
    db_max_overflow: int = 10
    db_pool_timeout_seconds: float = 10.0
    # Overload protection (app.core.overload, incident of 12.11.2026): requests the API runs at once — the storefront
    # (/api/v1/public/) and the rest (admin panel, CRM, /ready). Together no more than the connections above, or
    # threads and connections lock each other. Beyond that a request waits API_QUEUE_WAIT_SECONDS at most, up to
    # API_QUEUE_LIMIT of them per group, then gets 503 with Retry-After.
    api_public_concurrency: int = 12
    api_other_concurrency: int = 6
    api_queue_limit: int = 100
    api_queue_wait_seconds: float = 5.0
    site_url: str = 'https://www.ogk-chem.ru'
    # Private storage of customer attachments until they are delivered to the CRM.
    storage_dir: Path = Path('.runtime/files')
    max_attachment_bytes: int = 10 * 1024 * 1024
    # S3-compatible storage of attachments and media (TZ 12.1); empty S3_BUCKET — the local STORAGE_DIR.
    s3_bucket: str = ''
    s3_endpoint_url: str = ''
    s3_region: str = ''
    s3_access_key: str = ''
    s3_secret_key: str = ''
    # Folder inside the bucket, so staging and production can share one.
    s3_prefix: str = ''
    max_media_bytes: int = 20 * 1024 * 1024
    company_timezone: str = 'Europe/Moscow'

    # ── CRM, flow F1 (my-crm-project docs/site-integration.md) ──
    crm_url: str = ''
    crm_token: str = ''
    crm_signing_secret: str = ''
    # False keeps requests in the queue (they are still saved and mailed to sales): the CRM module is not ready
    # yet, or the CRM is being maintained. Undelivered alerts are off while delivery is off.
    crm_delivery_enabled: bool = False
    # Business remark of 31 October 2026: the API asks DNS whether the customer's mail domain exists.
    check_email_domains: bool = True
    crm_timeout_seconds: float = 15.0
    # ── CRM → site, flow F2: events signed by the CRM with this key (SITE_EVENTS_SECRET of the CRM) ──
    crm_events_secret: str = ''
    # Addresses the CRM calls from, comma-separated (networks allowed); empty — any address with a valid signature.
    crm_events_allowed_ips: str = ''

    # ── offline conversions, flow F3: stages of the CRM go to Yandex Metrica and GA4 ──
    # The counter numbers may also be set in the admin panel («Счётчики»); the panel wins.
    ym_counter_id: str = ''
    ga_measurement_id: str = ''
    # OAuth token of a Metrica user with access to the counter (offline conversions upload).
    metrika_oauth_token: str = ''
    # GA4 → Admin → Data streams → Measurement Protocol API secrets.
    ga_api_secret: str = ''
    # IndexNow (app.catalog.indexnow): the key is public by design — the storefront serves public/<key>.txt with it.
    # Sent only in production; empty — off.
    indexnow_key: str = '41433030a76ad83ad9dfc8ac27a3604e'
    # Stock of suppliers (app.catalog.competitors): None — checked only in production; true / false — by hand.
    competitor_stock_enabled: bool | None = None
    # Create private moderation cards in bounded batches from validated, fresh supplier evidence.
    competitor_auto_moderation_enabled: bool = False
    # How the check introduces itself to the suppliers' sites: a bot, without the company's name.
    competitor_user_agent: str = 'Mozilla/5.0 (compatible; StockCheck/1.0)'

    # ── search (TZ 6): Meilisearch behind app.catalog.search, rebuilt from PostgreSQL ──
    meili_url: str = 'http://127.0.0.1:7700'
    meili_key: str = 'development-master-key-0123456789'
    meili_index: str = 'products'
    search_timeout_seconds: float = 5.0
    # Requests to the search API from one address per minute (NFR-05); deeper pages are refused.
    search_rate_per_minute: int = 120
    search_max_page: int = 200
    # Shared limits of all API processes; empty — counted in each process.
    redis_url: str = ''

    # ── storefront cache: the worker drops ISR pages of changed products ──
    web_url: str = ''
    # Shared secret of the storefront and the API: cache drops, and the storefront's cached requests are not
    # counted against the search limits.
    revalidate_secret: str = ''

    # ── error reports (Sentry or GlitchTip, TZ 12.1); empty — only the logs ──
    sentry_dsn: str = ''

    # ── admin panel (TZ 13) ──
    # Encrypts TOTP secrets and signs preview links; in production a random string of at least 32 characters.
    secret_key: str = 'development-secret-key-change-me-0123456789'
    # Address of the admin panel: the only origin allowed to change data, and the base of its links.
    admin_url: str = 'http://127.0.0.1:5174'
    admin_session_hours: int = 12
    # Administrators must turn on a second factor before they can work (ADM-01); on outside development.
    require_totp: bool | None = None

    @property
    def totp_required(self) -> bool:
        return self.require_totp if self.require_totp is not None else self.environment != 'development'

    # ── mail ──
    smtp_host: str = ''
    smtp_port: int = 587
    smtp_user: str = ''
    smtp_password: str = ''
    smtp_starttls: bool = True
    mail_from: str = 'ОГК-ХИМ <noreply@ogk-chem.ru>'
    mail_reply_to: str = 'order@ogk-chem.ru'
    sales_email: str = 'order@ogk-chem.ru'
    # Full content of undelivered requests goes here (comma-separated); Telegram gets no personal data.
    alert_emails: str = 'order@ogk-chem.ru'

    # ── alerts ──
    telegram_bot_token: str = ''
    telegram_chat_id: str = ''
    alert_after_minutes: int = 15

    # ── antispam (RFQ-06) ──
    min_fill_ms: int = 3000
    # Soft limit: above it a request needs SmartCaptcha; hard limit: refused for the window.
    rate_soft_limit: int = 5
    rate_soft_window_minutes: int = 10
    rate_hard_limit: int = 20
    rate_hard_window_minutes: int = 60
    smartcaptcha_server_key: str = ''

    def verify(self) -> None:
        if self.environment == 'production':
            if not self.database_url.startswith('postgresql'):
                raise RuntimeError('Production requires PostgreSQL')
            if self.crm_delivery_enabled and not (self.crm_url and self.crm_token and self.crm_signing_secret):
                raise RuntimeError('CRM_DELIVERY_ENABLED needs CRM_URL, CRM_TOKEN and CRM_SIGNING_SECRET')
        if self.environment in ('production', 'staging') and (
                len(self.secret_key) < 32 or self.secret_key.startswith('development-')):
            raise RuntimeError('SECRET_KEY: a random string of at least 32 characters (scripts/init-env.py)')


settings = Settings()
settings.verify()
