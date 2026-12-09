-- DigitalRyze affiliate portal — SQLite schema
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL                      -- JSON
);

CREATE TABLE IF NOT EXISTS affiliates (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE,
    phone         TEXT NOT NULL DEFAULT '',
    code          TEXT NOT NULL UNIQUE,      -- referral code
    status        TEXT NOT NULL CHECK (status IN ('active','pending','suspended','rejected')),
    joined        TEXT NOT NULL,             -- YYYY-MM-DD
    payout_method TEXT NOT NULL DEFAULT 'UPI',
    upi           TEXT NOT NULL DEFAULT '',
    bank_name     TEXT NOT NULL DEFAULT '',
    acct          TEXT NOT NULL DEFAULT '',
    ifsc          TEXT NOT NULL DEFAULT '',
    pan           TEXT NOT NULL DEFAULT '',
    gstin         TEXT NOT NULL DEFAULT '',
    note          TEXT NOT NULL DEFAULT ''   -- internal, admins only
);

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    email         TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('admin','affiliate')),
    affiliate_id  TEXT REFERENCES affiliates(id) ON DELETE CASCADE,
    created_at    TEXT NOT NULL
);

-- Partner password-reset links. Only a hash of each link's token is stored.
CREATE TABLE IF NOT EXISTS password_resets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash  TEXT NOT NULL UNIQUE,
    source      TEXT NOT NULL CHECK (source IN ('self','admin')),  -- partner asked / admin created
    emailed     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    used_at     TEXT
);

CREATE TABLE IF NOT EXISTS clients (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    services     TEXT NOT NULL DEFAULT '[]', -- JSON list
    affiliate_id TEXT REFERENCES affiliates(id),
    referred     TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive')),
    attribution  TEXT NOT NULL DEFAULT 'approved'
);

CREATE TABLE IF NOT EXISTS leads (
    id           TEXT PRIMARY KEY,
    affiliate_id TEXT NOT NULL REFERENCES affiliates(id) ON DELETE CASCADE,
    company      TEXT NOT NULL,
    contact      TEXT NOT NULL DEFAULT '',
    email        TEXT NOT NULL DEFAULT '',
    phone        TEXT NOT NULL DEFAULT '',
    services     TEXT NOT NULL DEFAULT '[]',
    notes        TEXT NOT NULL DEFAULT '',
    submitted    TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
    dup_of       TEXT NOT NULL DEFAULT '',
    reason       TEXT NOT NULL DEFAULT '',
    client_id    TEXT
);

-- Money actually received. Refunds are stored as negative amounts.
CREATE TABLE IF NOT EXISTS payments (
    id           TEXT PRIMARY KEY,
    client_id    TEXT NOT NULL REFERENCES clients(id),
    date         TEXT NOT NULL,
    ref          TEXT NOT NULL,
    type         TEXT NOT NULL CHECK (type IN ('payment','refund')),
    received     REAL NOT NULL,
    gst          REAL NOT NULL DEFAULT 0,
    ad_spend     REAL NOT NULL DEFAULT 0,
    pass_through REAL NOT NULL DEFAULT 0,
    eligible     REAL NOT NULL,              -- received - gst - ad_spend - pass_through
    note         TEXT NOT NULL DEFAULT '',
    UNIQUE (ref, type)                       -- blocks duplicate payment records
);

-- Locked monthly statements (written on approval; snapshot of the calculation).
CREATE TABLE IF NOT EXISTS statements (
    affiliate_id TEXT NOT NULL REFERENCES affiliates(id),
    month        TEXT NOT NULL,              -- YYYY-MM
    status       TEXT NOT NULL CHECK (status IN ('approved','paid')),
    revenue      REAL NOT NULL,
    rate         REAL NOT NULL,
    tier         INTEGER NOT NULL,
    gross        REAL NOT NULL,
    adj          REAL NOT NULL,
    final        REAL NOT NULL,
    approved_at  TEXT NOT NULL,
    approved_by  TEXT NOT NULL,
    payout_id    TEXT,
    PRIMARY KEY (affiliate_id, month)
);

CREATE TABLE IF NOT EXISTS adjustments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    affiliate_id TEXT NOT NULL REFERENCES affiliates(id),
    month        TEXT NOT NULL,
    amount       REAL NOT NULL,
    reason       TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    created_by   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payouts (
    id           TEXT PRIMARY KEY,
    affiliate_id TEXT NOT NULL REFERENCES affiliates(id),
    periods      TEXT NOT NULL,              -- JSON list of YYYY-MM
    amount       REAL NOT NULL,              -- net of TDS
    tds          REAL NOT NULL DEFAULT 0,
    date         TEXT NOT NULL,
    method       TEXT NOT NULL,
    ref          TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL CHECK (status IN ('processing','paid','failed','reversed'))
);

CREATE TABLE IF NOT EXISTS audit_log (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at     TEXT NOT NULL,
    who    TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS ix_clients_aff  ON clients(affiliate_id);
CREATE INDEX IF NOT EXISTS ix_pay_client   ON payments(client_id);
CREATE INDEX IF NOT EXISTS ix_pay_date     ON payments(date);
CREATE INDEX IF NOT EXISTS ix_adj_aff_m    ON adjustments(affiliate_id, month);
