-- name: insert_market_comparison(attempt_id, kind, status, thorough, started_at, finished_at, planned_markets, settings, option_format, origin, destination, out_day, ret_day, target_out, target_ret, error, shopping_error, vendor_error)<!
INSERT INTO market_comparison (attempt_id, kind, status, thorough, started_at, finished_at,
                               planned_markets, settings, option_format, origin, destination,
                               out_day, ret_day, target_out, target_ret,
                               error, shopping_error, vendor_error)
VALUES (:attempt_id, :kind, :status, :thorough, :started_at, :finished_at,
        :planned_markets, :settings, :option_format, :origin, :destination,
        :out_day, :ret_day, :target_out, :target_ret,
        :error, :shopping_error, :vendor_error);

-- name: insert_market_results*!
INSERT INTO market_result (comparison_id, market, name, status, shopping_total, confirmed_total,
                           ranking_total, confirmation_status, vendor_eligible)
VALUES (:comparison_id, :market, :name, :status, :shopping_total, :confirmed_total,
        :ranking_total, :confirmation_status, :vendor_eligible);

-- name: insert_market_legs*!
INSERT INTO market_leg (comparison_id, market, direction, departure_hour, shopping_fetch_state,
                        shopping_finished_at, shopping_status, shopping_error,
                        vendor_status, vendor_error)
VALUES (:comparison_id, :market, :direction, :departure_hour, :shopping_fetch_state,
        :shopping_finished_at, :shopping_status, :shopping_error,
        :vendor_status, :vendor_error);

-- name: insert_market_shopping_options*!
INSERT INTO market_shopping_option (comparison_id, market, direction, position, origin, destination,
                                    departure, arrival, price, currency, stops, duration,
                                    payload, selected)
VALUES (:comparison_id, :market, :direction, :position, :origin, :destination,
        :departure, :arrival, :price, :currency, :stops, :duration,
        :payload, :selected);

-- name: insert_market_vendor_pages*!
INSERT INTO market_vendor_page (comparison_id, market, direction, page_no, finished_at, outcome, error)
VALUES (:comparison_id, :market, :direction, :page_no, :finished_at, :outcome, :error);

-- name: insert_market_vendor_offers*!
INSERT INTO market_vendor_offer (comparison_id, market, direction, page_no, position, vendor,
                                 price, currency, airline_direct, fare_name,
                                 original_amount, original_currency, chosen)
VALUES (:comparison_id, :market, :direction, :page_no, :position, :vendor,
        :price, :currency, :airline_direct, :fare_name,
        :original_amount, :original_currency, :chosen);

-- name: insert_market_roundtrips*!
INSERT INTO market_roundtrip (comparison_id, market, vendor_status, vendor_error)
VALUES (:comparison_id, :market, :vendor_status, :vendor_error);

-- name: insert_market_roundtrip_pages*!
INSERT INTO market_roundtrip_page (comparison_id, market, page_no, finished_at, outcome, error)
VALUES (:comparison_id, :market, :page_no, :finished_at, :outcome, :error);

-- name: insert_market_roundtrip_offers*!
INSERT INTO market_roundtrip_offer (comparison_id, market, page_no, position, vendor,
                                    price, currency, airline_direct, fare_name,
                                    original_amount, original_currency, chosen)
VALUES (:comparison_id, :market, :page_no, :position, :vendor,
        :price, :currency, :airline_direct, :fare_name,
        :original_amount, :original_currency, :chosen);
