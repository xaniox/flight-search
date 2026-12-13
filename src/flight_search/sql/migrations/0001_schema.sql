-- Step 1 of the cache schema (ADR 0017). The store runs every step once, in
-- order, and keeps the version reached in PRAGMA user_version. These comments
-- document the tables for queries of your own.
--
-- Nothing is deleted by flight-search. To clean up by hand, run
-- PRAGMA foreign_keys = ON before a DELETE, or the child rows stay, and VACUUM
-- after it, or the file does not shrink.

-- One cache identity: one query to one provider for the flight of one leg.
-- The trip's sides are stored; the flight's airports follow from them.
CREATE TABLE leg_query (
  id                INTEGER PRIMARY KEY,
  provider          TEXT    NOT NULL CHECK (provider IN ('fli', 'serpapi', 'searchapi')),
  -- The search's origins, where the trip starts, upper case, sorted, comma
  -- separated.
  trip_origins      TEXT    NOT NULL,
  -- The trip destinations the query asks for, in the same form.
  trip_destinations TEXT    NOT NULL,
  -- ISO date of the flight.
  day               TEXT    NOT NULL,
  -- out: the flight goes away from the trip's origins; ret: back to them.
  direction         TEXT    NOT NULL CHECK (direction IN ('out', 'ret')),
  -- Hour bounds sent to the provider as canonical JSON; '{}' for none.
  restrictions      TEXT    NOT NULL DEFAULT '{}' CHECK (json_valid(restrictions)),
  -- Search settings as canonical JSON: $.country is the market, $.currency
  -- the currency of the prices asked for.
  settings          TEXT    NOT NULL CHECK (json_valid(settings)),
  -- Departure airports of the flight: the trip's origins outbound, its
  -- destinations on the way back.
  origins           TEXT    NOT NULL GENERATED ALWAYS AS
                      (CASE direction WHEN 'out' THEN trip_origins ELSE trip_destinations END) VIRTUAL,
  -- Arrival airports of the flight: the other side.
  destinations      TEXT    NOT NULL GENERATED ALWAYS AS
                      (CASE direction WHEN 'out' THEN trip_destinations ELSE trip_origins END) VIRTUAL,
  -- 1: one trip destination, an own entry; 0: several, a batch.
  single            INTEGER NOT NULL GENERATED ALWAYS AS
                      (instr(trip_destinations, ',') = 0) VIRTUAL,
  -- A paid fallback asks for one trip destination without a window.
  CHECK (provider = 'fli' OR (single = 1 AND restrictions = '{}')),
  UNIQUE (trip_origins, day, direction, provider, restrictions, settings, trip_destinations)
) STRICT;

-- The history: one successful fetch of a leg_query per row.
CREATE TABLE leg_fetch (
  id            INTEGER PRIMARY KEY,
  query_id      INTEGER NOT NULL REFERENCES leg_query (id) ON DELETE CASCADE,
  -- Unix seconds, UTC.
  fetched_at    INTEGER NOT NULL,
  -- The payload format (store.OPTION_FORMAT) when it was written.
  option_format INTEGER NOT NULL,
  -- 0: asked, and the provider had no flight.
  option_count  INTEGER NOT NULL CHECK (option_count >= 0)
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
  -- ISO dates of the outbound and the return flight.
  out_day      TEXT    NOT NULL,
  ret_day      TEXT    NOT NULL,
  settings     TEXT    NOT NULL CHECK (json_valid(settings)),
  -- Unix seconds, UTC.
  fetched_at   INTEGER NOT NULL,
  -- NULL: asked, and the provider had no fare.
  price        REAL
) STRICT;
CREATE INDEX roundtrip_latest ON roundtrip_fetch
  (origins, destinations, out_day, ret_day, settings, fetched_at DESC, id DESC);

-- For queries of your own: one flight option per row with its fetch and
-- query. currency is the currency of the price; market the market asked.
CREATE VIEW option_view AS
SELECT o.*,
       -- The trip destination of the flight.
       CASE q.direction WHEN 'out' THEN o.destination ELSE o.origin END AS trip_destination,
       q.provider, q.trip_origins, q.trip_destinations, q.origins, q.destinations,
       q.day, q.direction, q.single, q.restrictions, q.settings,
       json_extract(q.settings, '$.country') AS market,
       f.fetched_at, datetime(f.fetched_at, 'unixepoch') AS fetched_utc,
       f.option_format
FROM flight_option o
JOIN leg_fetch f ON f.id = o.fetch_id
JOIN leg_query q ON q.id = f.query_id;

-- For queries of your own: one fetch per row with its query, also a fetch
-- without a flight. currency is the currency asked for in the settings;
-- cheapest the lowest price of the fetch, NULL when it had no flight.
CREATE VIEW fetch_view AS
SELECT q.trip_origins, q.trip_destinations, q.origins, q.destinations,
       q.day, q.direction, q.provider, q.single, q.restrictions, q.settings,
       json_extract(q.settings, '$.country') AS market,
       json_extract(q.settings, '$.currency') AS currency,
       f.id AS fetch_id, f.fetched_at,
       datetime(f.fetched_at, 'unixepoch') AS fetched_utc,
       f.option_format, f.option_count,
       (SELECT min(o.price) FROM flight_option o WHERE o.fetch_id = f.id) AS cheapest
FROM leg_fetch f
JOIN leg_query q ON q.id = f.query_id;

-- The market history (ADR 0017): every market comparison with at least one
-- finished market, appended once at its end. No search read knows these
-- tables, so a market answer never becomes a search hit (ADR 0015). Times
-- are Unix seconds, UTC, as in leg_fetch; days ISO dates; prices in the
-- currency named beside them.

-- One market comparison: its target, settings and end state.
CREATE TABLE market_comparison (
  id              INTEGER PRIMARY KEY,
  -- A UUID per accepted start; a comparison is written at most once.
  attempt_id      TEXT    NOT NULL UNIQUE,
  kind            TEXT    NOT NULL CHECK (kind IN ('pair', 'combination', 'oneway')),
  status          TEXT    NOT NULL CHECK (status IN ('done', 'cancelled', 'error')),
  -- 1: every booking page was loaded a second time.
  thorough        INTEGER NOT NULL CHECK (thorough IN (0, 1)),
  started_at      INTEGER NOT NULL,
  finished_at     INTEGER NOT NULL,
  -- The markets the comparison set out to check; market_result holds the
  -- ones that finished.
  planned_markets INTEGER NOT NULL CHECK (planned_markets >= 0),
  -- Search settings as canonical JSON: $.country is the own market,
  -- $.currency the reference currency.
  settings        TEXT    NOT NULL CHECK (json_valid(settings)),
  -- The payload format (store.OPTION_FORMAT) of target_* and the options.
  option_format   INTEGER NOT NULL,
  -- First departure and last arrival airport of the outbound target.
  origin          TEXT    NOT NULL,
  destination     TEXT    NOT NULL,
  out_day         TEXT    NOT NULL,
  -- NULL for a one-way comparison.
  ret_day         TEXT,
  -- The compared flights as JSON (store.OPTION_ADAPTER); target_ret NULL
  -- for a one-way comparison.
  target_out      TEXT    NOT NULL CHECK (json_valid(target_out)),
  target_ret      TEXT    CHECK (target_ret IS NULL OR json_valid(target_ret)),
  -- The job's error, the reason the market check or the vendor phase stopped.
  error           TEXT,
  shopping_error  TEXT,
  vendor_error    TEXT
) STRICT;
CREATE INDEX market_comparison_route ON market_comparison (origin, destination, out_day);

-- One market of a comparison, as the result showed it at the end.
CREATE TABLE market_result (
  comparison_id       INTEGER NOT NULL REFERENCES market_comparison (id) ON DELETE CASCADE,
  -- The Google Flights market (gl), for example DE.
  market              TEXT    NOT NULL,
  name                TEXT    NOT NULL,
  status              TEXT    NOT NULL
    CHECK (status IN ('priced', 'not_seen', 'currency_mismatch', 'failed')),
  -- Sum of the shopping prices; NULL unless every leg was priced.
  shopping_total      REAL    CHECK (shopping_total IS NULL OR shopping_total >= 0),
  -- Vendor prices where confirmed, shopping prices for the other legs.
  confirmed_total     REAL    CHECK (confirmed_total IS NULL OR confirmed_total >= 0),
  -- The total the comparison ranked by, unrounded.
  ranking_total       REAL    CHECK (ranking_total IS NULL OR ranking_total >= 0),
  confirmation_status TEXT    NOT NULL CHECK (confirmation_status IN ('full', 'partial', 'none')),
  -- 1: every leg kept a flight to book, so the vendor phase checked it.
  vendor_eligible     INTEGER NOT NULL CHECK (vendor_eligible IN (0, 1)),
  PRIMARY KEY (comparison_id, market)
) STRICT, WITHOUT ROWID;
CREATE INDEX market_result_market ON market_result (market, comparison_id);

-- One direction of a market: its shopping request and its vendor check.
CREATE TABLE market_leg (
  comparison_id        INTEGER NOT NULL,
  market               TEXT    NOT NULL,
  direction            TEXT    NOT NULL CHECK (direction IN ('out', 'ret')),
  -- The departure hour sent as the window; NULL for none.
  departure_hour       INTEGER CHECK (departure_hour IS NULL OR departure_hour BETWEEN 0 AND 23),
  -- not_requested: never sent (cancelled); request_failed: no answer;
  -- received: the answer is in market_shopping_option.
  shopping_fetch_state TEXT    NOT NULL
    CHECK (shopping_fetch_state IN ('not_requested', 'request_failed', 'received')),
  -- NULL when the request was never sent.
  shopping_finished_at INTEGER,
  shopping_status      TEXT    NOT NULL
    CHECK (shopping_status IN ('priced', 'not_seen', 'currency_mismatch', 'failed')),
  shopping_error       TEXT,
  -- NULL: not checked; else how many vendor prices the booking page gave.
  vendor_status        TEXT    CHECK (vendor_status IS NULL OR vendor_status IN ('full', 'partial', 'failed')),
  vendor_error         TEXT,
  PRIMARY KEY (comparison_id, market, direction),
  FOREIGN KEY (comparison_id, market)
    REFERENCES market_result (comparison_id, market) ON DELETE CASCADE
) STRICT, WITHOUT ROWID;

-- Every option of a shopping answer, in the order Google sent them.
CREATE TABLE market_shopping_option (
  comparison_id INTEGER NOT NULL,
  market        TEXT    NOT NULL,
  direction     TEXT    NOT NULL,
  position      INTEGER NOT NULL CHECK (position >= 0),
  -- First departure and last arrival airport, local ISO times.
  origin        TEXT    NOT NULL,
  destination   TEXT    NOT NULL,
  departure     TEXT    NOT NULL,
  arrival       TEXT    NOT NULL,
  price         REAL    NOT NULL CHECK (price >= 0),
  currency      TEXT    NOT NULL,
  stops         INTEGER NOT NULL CHECK (stops >= 0),
  -- Minutes.
  duration      INTEGER NOT NULL CHECK (duration >= 0),
  -- The whole option as JSON (store.OPTION_ADAPTER).
  payload       TEXT    NOT NULL CHECK (json_valid(payload)),
  -- 1: the flight the comparison matched to its target.
  selected      INTEGER NOT NULL CHECK (selected IN (0, 1)),
  PRIMARY KEY (comparison_id, market, direction, position),
  FOREIGN KEY (comparison_id, market, direction)
    REFERENCES market_leg (comparison_id, market, direction) ON DELETE CASCADE
) STRICT, WITHOUT ROWID;
-- At most one matched option per leg.
CREATE UNIQUE INDEX market_shopping_option_selected
  ON market_shopping_option (comparison_id, market, direction) WHERE selected = 1;

-- Every evaluated load of a booking page, a reload included; page_no from 1.
CREATE TABLE market_vendor_page (
  comparison_id INTEGER NOT NULL,
  market        TEXT    NOT NULL,
  direction     TEXT    NOT NULL,
  page_no       INTEGER NOT NULL CHECK (page_no >= 1),
  finished_at   INTEGER NOT NULL,
  -- parsed: the booking response was read (perhaps without an offer);
  -- no_response: none came; failed: the load broke, see error.
  outcome       TEXT    NOT NULL CHECK (outcome IN ('parsed', 'no_response', 'failed')),
  error         TEXT,
  PRIMARY KEY (comparison_id, market, direction, page_no),
  FOREIGN KEY (comparison_id, market, direction)
    REFERENCES market_leg (comparison_id, market, direction) ON DELETE CASCADE
) STRICT, WITHOUT ROWID;

-- Every vendor offer of a parsed page, in page order; no vendor links.
CREATE TABLE market_vendor_offer (
  comparison_id  INTEGER NOT NULL,
  market         TEXT    NOT NULL,
  direction      TEXT    NOT NULL,
  page_no        INTEGER NOT NULL,
  position       INTEGER NOT NULL CHECK (position >= 0),
  vendor         TEXT,
  price          REAL    NOT NULL CHECK (price >= 0),
  -- May be missing; only offers in the reference currency can be chosen.
  currency       TEXT,
  -- 1: sold by the airline itself.
  airline_direct INTEGER NOT NULL CHECK (airline_direct IN (0, 1)),
  fare_name      TEXT,
  -- 1: the offer the comparison took for this leg.
  chosen         INTEGER NOT NULL CHECK (chosen IN (0, 1)),
  PRIMARY KEY (comparison_id, market, direction, page_no, position),
  FOREIGN KEY (comparison_id, market, direction, page_no)
    REFERENCES market_vendor_page (comparison_id, market, direction, page_no) ON DELETE CASCADE
) STRICT, WITHOUT ROWID;
-- At most one chosen offer per leg.
CREATE UNIQUE INDEX market_vendor_offer_chosen
  ON market_vendor_offer (comparison_id, market, direction) WHERE chosen = 1;
