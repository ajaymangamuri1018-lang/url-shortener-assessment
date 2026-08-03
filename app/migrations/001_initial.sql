PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS urls (
    short_code TEXT PRIMARY KEY,
    original_url TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    click_count INTEGER NOT NULL DEFAULT 0 CHECK (click_count >= 0)
);

CREATE TABLE IF NOT EXISTS click_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    short_code TEXT NOT NULL REFERENCES urls(short_code),
    clicked_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    idempotency_key TEXT PRIMARY KEY,
    request_hash TEXT NOT NULL,
    short_code TEXT NOT NULL REFERENCES urls(short_code),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_click_events_code_time
    ON click_events(short_code, clicked_at DESC);
CREATE INDEX IF NOT EXISTS idx_urls_expires_at
    ON urls(expires_at) WHERE expires_at IS NOT NULL;

