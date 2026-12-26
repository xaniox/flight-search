-- The booking pages of a market comparison hang on their market instead of one
-- leg, so the page of one ticket for both flights stands beside those of the
-- single flights, and an offer keeps the amount in the vendor's own currency.
-- The tables are built anew: SQLite cannot change a foreign key. Their rows are
-- copied first; then the offers go before the pages, so nothing cascades.
ALTER TABLE market_vendor_offer RENAME TO old_market_vendor_offer;
ALTER TABLE market_vendor_page RENAME TO old_market_vendor_page;

-- Every evaluated load of a booking page, a reload included; page_no from 1.
CREATE TABLE market_vendor_page (
  comparison_id INTEGER NOT NULL,
  market        TEXT    NOT NULL,
  -- out or ret: one flight, as in market_leg; both: one ticket for both flights,
  -- checked for the own market and the cheapest ones only.
  direction     TEXT    NOT NULL,
  page_no       INTEGER NOT NULL CHECK (page_no >= 1),
  finished_at   INTEGER NOT NULL,
  -- parsed: the booking response was read (perhaps without an offer);
  -- no_response: none came; failed: the load broke, see error.
  outcome       TEXT    NOT NULL,
  error         TEXT,
  PRIMARY KEY (comparison_id, market, direction, page_no),
  FOREIGN KEY (comparison_id, market)
    REFERENCES market_result (comparison_id, market) ON DELETE CASCADE
) STRICT, WITHOUT ROWID;

-- Every vendor offer of a parsed page, in page order; no vendor links.
CREATE TABLE market_vendor_offer (
  comparison_id     INTEGER NOT NULL,
  market            TEXT    NOT NULL,
  direction         TEXT    NOT NULL,
  page_no           INTEGER NOT NULL,
  position          INTEGER NOT NULL CHECK (position >= 0),
  vendor            TEXT,
  -- For both flights together when direction is both.
  price             REAL    NOT NULL CHECK (price >= 0),
  -- May be missing; only offers in the reference currency can be chosen.
  currency          TEXT,
  -- What the vendor charges in its own currency, as Google shows it beside
  -- price. Both NULL: the vendor charges price itself, or the offer is from
  -- before this step.
  original_amount   REAL    CHECK (original_amount >= 0),
  original_currency TEXT,
  -- 1: sold by the airline itself.
  airline_direct    INTEGER NOT NULL CHECK (airline_direct IN (0, 1)),
  fare_name         TEXT,
  -- 1: the offer the comparison took for this direction.
  chosen            INTEGER NOT NULL CHECK (chosen IN (0, 1)),
  PRIMARY KEY (comparison_id, market, direction, page_no, position),
  FOREIGN KEY (comparison_id, market, direction, page_no)
    REFERENCES market_vendor_page (comparison_id, market, direction, page_no) ON DELETE CASCADE
) STRICT, WITHOUT ROWID;

INSERT INTO market_vendor_page (comparison_id, market, direction, page_no, finished_at, outcome, error)
SELECT comparison_id, market, direction, page_no, finished_at, outcome, error
FROM old_market_vendor_page;

INSERT INTO market_vendor_offer (comparison_id, market, direction, page_no, position, vendor,
                                 price, currency, airline_direct, fare_name, chosen)
SELECT comparison_id, market, direction, page_no, position, vendor,
       price, currency, airline_direct, fare_name, chosen
FROM old_market_vendor_offer;

DROP TABLE old_market_vendor_offer;
DROP TABLE old_market_vendor_page;

-- At most one chosen offer per market and direction.
CREATE UNIQUE INDEX market_vendor_offer_chosen
  ON market_vendor_offer (comparison_id, market, direction) WHERE chosen = 1;
