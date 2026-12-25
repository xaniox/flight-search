-- The common ticket for both flights of a market, checked for the own market and
-- the cheapest ones only; a market without a row was not checked.
CREATE TABLE market_roundtrip (
  comparison_id INTEGER NOT NULL,
  market        TEXT    NOT NULL,
  -- How many vendor prices the booking page gave, as in market_leg.
  vendor_status TEXT    NOT NULL CHECK (vendor_status IN ('full', 'partial', 'failed')),
  vendor_error  TEXT,
  PRIMARY KEY (comparison_id, market),
  FOREIGN KEY (comparison_id, market)
    REFERENCES market_result (comparison_id, market) ON DELETE CASCADE
) STRICT, WITHOUT ROWID;

-- Every evaluated load of its booking page, as in market_vendor_page.
CREATE TABLE market_roundtrip_page (
  comparison_id INTEGER NOT NULL,
  market        TEXT    NOT NULL,
  page_no       INTEGER NOT NULL CHECK (page_no >= 1),
  finished_at   INTEGER NOT NULL,
  outcome       TEXT    NOT NULL CHECK (outcome IN ('parsed', 'no_response', 'failed')),
  error         TEXT,
  PRIMARY KEY (comparison_id, market, page_no),
  FOREIGN KEY (comparison_id, market)
    REFERENCES market_roundtrip (comparison_id, market) ON DELETE CASCADE
) STRICT, WITHOUT ROWID;

-- Every vendor offer of a parsed page, as in market_vendor_offer; price is for
-- both flights together.
CREATE TABLE market_roundtrip_offer (
  comparison_id     INTEGER NOT NULL,
  market            TEXT    NOT NULL,
  page_no           INTEGER NOT NULL,
  position          INTEGER NOT NULL CHECK (position >= 0),
  vendor            TEXT,
  price             REAL    NOT NULL CHECK (price >= 0),
  currency          TEXT,
  airline_direct    INTEGER NOT NULL CHECK (airline_direct IN (0, 1)),
  fare_name         TEXT,
  original_amount   REAL    CHECK (original_amount IS NULL OR original_amount >= 0),
  original_currency TEXT    CHECK ((original_currency IS NULL) = (original_amount IS NULL)),
  chosen            INTEGER NOT NULL CHECK (chosen IN (0, 1)),
  PRIMARY KEY (comparison_id, market, page_no, position),
  FOREIGN KEY (comparison_id, market, page_no)
    REFERENCES market_roundtrip_page (comparison_id, market, page_no) ON DELETE CASCADE
) STRICT, WITHOUT ROWID;
-- At most one chosen offer per round trip.
CREATE UNIQUE INDEX market_roundtrip_offer_chosen
  ON market_roundtrip_offer (comparison_id, market) WHERE chosen = 1;
