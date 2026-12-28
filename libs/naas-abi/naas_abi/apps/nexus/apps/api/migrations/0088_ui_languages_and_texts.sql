-- The languages and texts of the web app a platform admin changed (#2193): Platform
-- Settings › Language. The catalogs that ship with the code (languages.json,
-- apps/web/messages/<code>.json) stay the source; these rows go over them.
--
-- `ui_languages`: the languages added, by code (de, pt-BR), each with its own name. Such a
-- language has no catalog: its texts are the English ones until they are translated.
-- `ui_texts`: the texts edited, one row per language and key; no row is the catalog's text.
--
-- Datetimes are naive UTC. Runs at every start: IF NOT EXISTS, on PostgreSQL and on SQLite.
CREATE TABLE IF NOT EXISTS ui_languages (
    code VARCHAR(16) PRIMARY KEY,
    name VARCHAR(64) NOT NULL,
    created_by VARCHAR(255) REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ui_texts (
    language VARCHAR(16) NOT NULL,
    key VARCHAR(255) NOT NULL,
    text TEXT NOT NULL,
    updated_by VARCHAR(255) REFERENCES users(id) ON DELETE SET NULL,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (language, key)
);
