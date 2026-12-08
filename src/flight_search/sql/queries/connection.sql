-- name: configure_connection#
-- Run on every new connection before its first transaction: SQLite ignores
-- foreign_keys inside one. The busy timeout comes from sqlite3.connect.
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

-- name: user_version()$
-- The number of migration steps the file has run.
PRAGMA user_version;
