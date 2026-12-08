-- Step 1 of the cache schema (ADR 0017). The store runs every step once, in
-- order, and keeps the version reached in PRAGMA user_version. These comments
-- document the tables for queries of your own.
--
-- Nothing is deleted by flight-search. To clean up by hand, run
-- PRAGMA foreign_keys = ON before a DELETE, or the child rows stay, and VACUUM
-- after it, or the file does not shrink.

-- One cache identity: one query to one provider for the flight of one leg.
CREATE TABLE leg_query (
  id           INTEGER PRIMARY KEY,
  provider     TEXT    NOT NULL CHECK (provider IN ('fli', 'serpapi', 'searchapi')),
  -- Departure airports of the flight, upper case, sorted, comma separated.
  origins      TEXT    NOT NULL,
  -- Arrival airports of the flight, in the same form.
  destinations TEXT    NOT NULL,
  -- ISO date of the flight.
  day          TEXT    NOT NULL,
  -- out: the flight goes away from the trip's origins; ret: back to them.
  direction    TEXT    NOT NULL CHECK (direction IN ('out', 'ret')),
  -- 1: one trip destination (the destinations of an outbound flight, the
  -- origins of a return flight); 0: several.
  single       INTEGER NOT NULL CHECK (single IN (0, 1)),
  -- Hour bounds sent to the provider as canonical JSON; '' for none.
  restrictions TEXT    NOT NULL DEFAULT '',
  -- Search settings as canonical JSON, the market (country) included.
  settings     TEXT    NOT NULL CHECK (json_valid(settings)),
  -- A paid fallback asks for one trip destination without a window.
  CHECK (provider = 'fli' OR (single = 1 AND restrictions = '')),
  UNIQUE (origins, destinations, day, direction, provider, restrictions, settings)
) STRICT;
-- The per-airport entries, looked up from the side of the trip destinations.
CREATE INDEX leg_query_out_single ON leg_query (destinations, day)
  WHERE single = 1 AND direction = 'out';
CREATE INDEX leg_query_ret_single ON leg_query (origins, day)
  WHERE single = 1 AND direction = 'ret';

-- The history: one successful fetch of a leg_query per row.
CREATE TABLE leg_fetch (
  id           INTEGER PRIMARY KEY,
  query_id     INTEGER NOT NULL REFERENCES leg_query (id) ON DELETE CASCADE,
  -- Unix seconds, UTC.
  fetched_at   INTEGER NOT NULL,
  -- The payload format (store.OPTION_FORMAT) when it was written.
  format       INTEGER NOT NULL,
  -- 0: asked, and the provider had no flight.
  option_count INTEGER NOT NULL CHECK (option_count >= 0)
) STRICT;
-- The newest fetch first; the id decides between two fetches of one second.
CREATE INDEX leg_fetch_latest ON leg_fetch (query_id, fetched_at DESC, id DESC);

-- One flight option of a fetch: the columns to query by, and the payload to
-- rebuild it from.
CREATE TABLE flight_option (
  fetch_id    INTEGER NOT NULL REFERENCES leg_fetch (id) ON DELETE CASCADE,
  -- Order as the provider delivered the options.
  position    INTEGER NOT NULL,
  -- First departure and last arrival airport of the option.
  origin      TEXT    NOT NULL,
  destination TEXT    NOT NULL,
  -- Local times, ISO.
  departure   TEXT    NOT NULL,
  arrival     TEXT    NOT NULL,
  price       REAL    NOT NULL,
  currency    TEXT    NOT NULL,
  stops       INTEGER NOT NULL,
  -- Minutes.
  duration    INTEGER NOT NULL,
  -- The selling airline of each leg, comma separated.
  airlines    TEXT    NOT NULL,
  -- The whole option as JSON (store.OPTION_ADAPTER).
  payload     TEXT    NOT NULL CHECK (json_valid(payload)),
  PRIMARY KEY (fetch_id, position)
) STRICT, WITHOUT ROWID;
CREATE INDEX flight_option_destination ON flight_option (destination, departure);
CREATE INDEX flight_option_origin ON flight_option (origin, departure);

-- The comparison price of a real round-trip fare, one fetch per row.
CREATE TABLE roundtrip_fetch (
  id           INTEGER PRIMARY KEY,
  -- The trip's origins, upper case, sorted, comma separated.
  origins      TEXT    NOT NULL,
  -- The airports of the destination city, in the same form.
  destinations TEXT    NOT NULL,
  depart_day   TEXT    NOT NULL,
  return_day   TEXT    NOT NULL,
  settings     TEXT    NOT NULL CHECK (json_valid(settings)),
  -- Unix seconds, UTC.
  fetched_at   INTEGER NOT NULL,
  -- NULL: asked, and the provider had no fare.
  price        REAL
) STRICT;
CREATE INDEX roundtrip_latest ON roundtrip_fetch
  (origins, destinations, depart_day, return_day, settings, fetched_at DESC, id DESC);

-- For queries of your own: one flight option per row with its fetch and query.
CREATE VIEW option_view AS
SELECT o.*,
       -- The trip destination of the flight.
       CASE q.direction WHEN 'out' THEN o.destination ELSE o.origin END AS trip_destination,
       q.provider, q.origins, q.destinations, q.day, q.direction, q.single,
       q.restrictions, q.settings, f.fetched_at,
       datetime(f.fetched_at, 'unixepoch') AS fetched_utc, f.format
FROM flight_option o
JOIN leg_fetch f ON f.id = o.fetch_id
JOIN leg_query q ON q.id = f.query_id;
