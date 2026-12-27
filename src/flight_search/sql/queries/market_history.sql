-- name: insert_market_comparison(attempt_id, kind, status, thorough, started_at, finished_at, planned_markets, settings, option_format, origin, destination, out_day, ret_day, target_out, target_ret, error, shopping_error, vendor_error)<!
INSERT INTO market_comparison (attempt_id, kind, status, thorough, started_at, finished_at,
                               planned_markets, settings, option_format, origin, destination,
                               out_day, ret_day, target_out, target_ret,
                               error, shopping_error, vendor_error)
VALUES (:attempt_id, :kind, :status, :thorough, :started_at, :finished_at,
        :planned_markets, :settings, :option_format, :origin, :destination,
        :out_day, :ret_day, :target_out, :target_ret,
        :error, :shopping_error, :vendor_error);

-- name: insert_market_result*!
INSERT INTO market_result (comparison_id, market, name, status, shopping_total, confirmed_total,
                           ranking_total, confirmation_status, vendor_eligible)
VALUES (:comparison_id, :market, :name, :status, :shopping_total, :confirmed_total,
        :ranking_total, :confirmation_status, :vendor_eligible);

-- name: insert_market_leg*!
INSERT INTO market_leg (comparison_id, market, direction, departure_hour, shopping_fetch_state,
                        shopping_finished_at, shopping_status, shopping_error,
                        vendor_status, vendor_error)
VALUES (:comparison_id, :market, :direction, :departure_hour, :shopping_fetch_state,
        :shopping_finished_at, :shopping_status, :shopping_error,
        :vendor_status, :vendor_error);

-- name: insert_market_shopping_option*!
INSERT INTO market_shopping_option (comparison_id, market, direction, position, origin, destination,
                                    departure, arrival, price, currency, stops, duration,
                                    payload, selected)
VALUES (:comparison_id, :market, :direction, :position, :origin, :destination,
        :departure, :arrival, :price, :currency, :stops, :duration,
        :payload, :selected);

-- name: insert_market_vendor_page*!
INSERT INTO market_vendor_page (comparison_id, market, direction, page_no, finished_at, outcome, error)
VALUES (:comparison_id, :market, :direction, :page_no, :finished_at, :outcome, :error);

-- name: insert_market_vendor_offer*!
INSERT INTO market_vendor_offer (comparison_id, market, direction, page_no, position, vendor,
                                 price, currency, airline_direct, fare_name,
                                 original_amount, original_currency, chosen)
VALUES (:comparison_id, :market, :direction, :page_no, :position, :vendor,
        :price, :currency, :airline_direct, :fare_name,
        :original_amount, :original_currency, :chosen);

-- name: market_comparisons(origin, destination, out_day, ret_day, adults, cabin, country, currency, min_format)
-- The comparisons of one route, its days and its travellers that checked all
-- markets, the newest first.
SELECT id, thorough, finished_at, target_out, target_ret, error, vendor_error
FROM market_comparison
WHERE origin = :origin AND destination = :destination
  AND out_day = :out_day AND ret_day IS :ret_day
  AND settings ->> 'adults' = :adults AND settings ->> 'cabin' = :cabin
  AND settings ->> 'country' IS :country AND settings ->> 'currency' = :currency
  AND status = 'done' AND shopping_error IS NULL
  AND option_format >= :min_format
ORDER BY finished_at DESC, id DESC;

-- name: market_legs_of(comparison_id)
-- Each with the compared flight alone; the other options of an answer are many
-- and not shown.
SELECT l.market, r.name, l.direction, l.shopping_status, l.shopping_error, o.payload
FROM market_leg l
JOIN market_result r USING (comparison_id, market)
LEFT JOIN market_shopping_option o
  ON o.comparison_id = l.comparison_id AND o.market = l.market
  AND o.direction = l.direction AND o.selected = 1
WHERE l.comparison_id = :comparison_id
ORDER BY l.market, l.direction;

-- name: market_vendor_offers_of(comparison_id)
-- One row per offer, and one with position NULL for a page without any.
SELECT *
FROM market_vendor_page
LEFT JOIN market_vendor_offer USING (comparison_id, market, direction, page_no)
WHERE comparison_id = :comparison_id
ORDER BY market, direction, page_no, position;

-- name: market_comparisons_on(out_day, ret_day, adults, cabin, country, currency, min_format)
-- The ID is derived from the payload, so old rows need no migration.
SELECT id, thorough, finished_at, target_out, target_ret, error, vendor_error
FROM market_comparison
WHERE out_day = :out_day AND ret_day IS :ret_day
  AND settings ->> 'adults' = :adults AND settings ->> 'cabin' = :cabin
  AND settings ->> 'country' IS :country AND settings ->> 'currency' = :currency
  AND status = 'done' AND shopping_error IS NULL
  AND option_format >= :min_format
ORDER BY finished_at DESC, id DESC;

-- name: flight_options_on(day, adults, cabin, country, currency, min_format)
SELECT o.payload, f.fetched_at,
       (q.settings ->> 'adults' = :adults AND q.settings ->> 'cabin' = :cabin
        AND q.settings ->> 'country' IS :country
        AND q.settings ->> 'currency' = :currency) AS preferred
FROM flight_option o
JOIN leg_fetch f ON f.id = o.fetch_id
JOIN leg_query q ON q.id = f.query_id
WHERE o.departure >= :day AND o.departure < date(:day, '+1 day')
  AND f.option_format >= :min_format
ORDER BY preferred DESC, f.fetched_at DESC, f.id DESC, o.position;
