-- name: upsert_leg_query(provider, trip_origins, trip_destinations, day, direction, restrictions, settings)^
-- The id of the identity, created on its first fetch; the update only lets
-- RETURNING name an existing row.
INSERT INTO leg_query (provider, trip_origins, trip_destinations, day, direction, restrictions, settings)
VALUES (:provider, :trip_origins, :trip_destinations, :day, :direction, :restrictions, :settings)
ON CONFLICT (trip_origins, day, direction, provider, restrictions, settings, trip_destinations)
DO UPDATE SET day = excluded.day
RETURNING id;

-- name: insert_leg_fetch(query_id, fetched_at, option_format, option_count)<!
INSERT INTO leg_fetch (query_id, fetched_at, option_format, option_count)
VALUES (:query_id, :fetched_at, :option_format, :option_count);

-- name: insert_flight_options*!
INSERT INTO flight_option (fetch_id, position, origin, destination, departure, arrival,
                           price, currency, stops, duration, airlines, payload)
VALUES (:fetch_id, :position, :origin, :destination, :departure, :arrival,
        :price, :currency, :stops, :duration, :airlines, :payload);

-- name: latest_leg_fetch(provider, trip_origins, trip_destinations, day, direction, restrictions, settings, oldest, min_format)^
-- The newest readable fetch of the identity that is not older than oldest,
-- without the payloads.
SELECT f.id AS fetch_id, f.fetched_at, f.option_count
FROM leg_query q
JOIN leg_fetch f ON f.query_id = q.id
WHERE q.provider = :provider
  AND q.trip_origins = :trip_origins
  AND q.trip_destinations = :trip_destinations
  AND q.day = :day
  AND q.direction = :direction
  AND q.restrictions = :restrictions
  AND q.settings = :settings
  AND f.fetched_at >= :oldest
  AND f.option_format >= :min_format
ORDER BY f.fetched_at DESC, f.id DESC
LIMIT 1;

-- name: single_entries(trip_origins, trip_destinations, providers, day, direction, restrictions, settings, oldest, min_format)
-- The own entry of each trip destination per provider: its newest readable
-- fetch not older than oldest, also an empty one, without the payloads.
-- trip_destinations and providers are JSON lists.
SELECT q.trip_destinations AS destination, q.provider,
       f.id AS fetch_id, f.fetched_at, f.option_count
FROM leg_query q
JOIN leg_fetch f ON f.id = (
  SELECT id FROM leg_fetch
  WHERE query_id = q.id AND fetched_at >= :oldest AND option_format >= :min_format
  ORDER BY fetched_at DESC, id DESC
  LIMIT 1
)
WHERE q.trip_origins = :trip_origins
  AND q.trip_destinations IN (SELECT value FROM json_each(:trip_destinations))
  AND q.day = :day
  AND q.direction = :direction
  AND q.provider IN (SELECT value FROM json_each(:providers))
  -- A paid entry has no window and answers every window (ADR 0018).
  AND q.restrictions = CASE q.provider WHEN 'fli' THEN :restrictions ELSE '{}' END
  AND q.settings = :settings
ORDER BY destination, provider;

-- name: batch_part_entries(provider, trip_origins, trip_destinations, day, direction, restrictions, settings, oldest, min_format)
-- The newest readable fetch not older than oldest of each batch whose trip
-- destinations are all in the JSON list trip_destinations, without the
-- payloads.
SELECT q.trip_destinations, f.id AS fetch_id, f.fetched_at, f.option_count
FROM leg_query q
JOIN leg_fetch f ON f.id = (
  SELECT id FROM leg_fetch
  WHERE query_id = q.id AND fetched_at >= :oldest AND option_format >= :min_format
  ORDER BY fetched_at DESC, id DESC
  LIMIT 1
)
WHERE q.provider = :provider
  AND q.trip_origins = :trip_origins
  AND q.single = 0
  AND q.day = :day
  AND q.direction = :direction
  AND q.restrictions = :restrictions
  AND q.settings = :settings
  AND NOT EXISTS (
    -- Airport codes hold no quote, so the comma list becomes a JSON list.
    SELECT 1 FROM json_each('["' || replace(q.trip_destinations, ',', '","') || '"]') AS d
    WHERE d.value NOT IN (SELECT value FROM json_each(:trip_destinations))
  )
ORDER BY q.trip_destinations;

-- name: options_of_fetches(fetch_ids)
-- The payloads of the fetches named in the JSON list fetch_ids, in order.
SELECT fetch_id, payload
FROM flight_option
WHERE fetch_id IN (SELECT value FROM json_each(:fetch_ids))
ORDER BY fetch_id, position;
