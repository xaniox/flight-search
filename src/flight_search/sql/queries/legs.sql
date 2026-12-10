-- name: upsert_leg_query(provider, origins, destinations, day, direction, single, restrictions, settings)^
-- The id of the identity, created on its first fetch.
INSERT INTO leg_query (provider, origins, destinations, day, direction, single, restrictions, settings)
VALUES (:provider, :origins, :destinations, :day, :direction, :single, :restrictions, :settings)
ON CONFLICT (origins, destinations, day, direction, provider, restrictions, settings)
DO UPDATE SET single = excluded.single
RETURNING id;

-- name: insert_leg_fetch(query_id, fetched_at, format, option_count)<!
INSERT INTO leg_fetch (query_id, fetched_at, format, option_count)
VALUES (:query_id, :fetched_at, :format, :option_count);

-- name: insert_flight_options*!
INSERT INTO flight_option (fetch_id, position, origin, destination, departure, arrival,
                           price, currency, stops, duration, airlines, payload)
VALUES (:fetch_id, :position, :origin, :destination, :departure, :arrival,
        :price, :currency, :stops, :duration, :airlines, :payload);

-- name: latest_leg_fetch(provider, origins, destinations, day, direction, restrictions, settings, oldest, min_format)^
-- The newest readable fetch of the identity that is not older than oldest.
SELECT f.id, f.fetched_at
FROM leg_query q
JOIN leg_fetch f ON f.query_id = q.id
WHERE q.provider = :provider
  AND q.origins = :origins
  AND q.destinations = :destinations
  AND q.day = :day
  AND q.direction = :direction
  AND q.restrictions = :restrictions
  AND q.settings = :settings
  AND f.fetched_at >= :oldest
  AND f.format >= :min_format
ORDER BY f.fetched_at DESC, f.id DESC
LIMIT 1;

-- name: option_payloads(fetch_id)
SELECT payload FROM flight_option WHERE fetch_id = :fetch_id ORDER BY position;

-- name: fresh_single_destinations(home, trip_destinations, day, direction, restrictions, settings, oldest, min_format)
-- The trip destinations with a readable fli entry of their own that is not
-- older than oldest. home is the other side of the flight: its origins
-- outbound, its destinations on the way back; trip_destinations a JSON list.
SELECT DISTINCT CASE q.direction WHEN 'out' THEN q.destinations ELSE q.origins END AS destination
FROM leg_query q
JOIN leg_fetch f ON f.query_id = q.id
WHERE q.single = 1
  AND q.provider = 'fli'
  AND q.day = :day
  AND q.direction = :direction
  AND q.restrictions = :restrictions
  AND q.settings = :settings
  AND (
    (q.direction = 'out' AND q.origins = :home
     AND q.destinations IN (SELECT value FROM json_each(:trip_destinations)))
    OR
    (q.direction = 'ret' AND q.destinations = :home
     AND q.origins IN (SELECT value FROM json_each(:trip_destinations)))
  )
  AND f.fetched_at >= :oldest
  AND f.format >= :min_format;

-- name: single_fetches(home, trip_destinations, providers, day, direction, restrictions, settings, oldest, min_format)
-- The newest readable fetch of each own entry of the trip destinations, one
-- row per option and one row without a payload for an empty fetch. home is
-- the other side of the flight as in fresh_single_destinations;
-- trip_destinations and providers are JSON lists.
WITH latest AS (
  SELECT CASE q.direction WHEN 'out' THEN q.destinations ELSE q.origins END AS destination,
         q.provider,
         f.id AS fetch_id,
         f.fetched_at,
         ROW_NUMBER() OVER (PARTITION BY q.id ORDER BY f.fetched_at DESC, f.id DESC) AS rank
  FROM leg_query q
  JOIN leg_fetch f ON f.query_id = q.id
  WHERE q.single = 1
    AND q.provider IN (SELECT value FROM json_each(:providers))
    AND q.day = :day
    AND q.direction = :direction
    AND q.restrictions = :restrictions
    AND q.settings = :settings
    AND (
      (q.direction = 'out' AND q.origins = :home
       AND q.destinations IN (SELECT value FROM json_each(:trip_destinations)))
      OR
      (q.direction = 'ret' AND q.destinations = :home
       AND q.origins IN (SELECT value FROM json_each(:trip_destinations)))
    )
    AND f.fetched_at >= :oldest
    AND f.format >= :min_format
)
SELECT l.destination, l.provider, l.fetched_at, o.payload
FROM latest l
LEFT JOIN flight_option o ON o.fetch_id = l.fetch_id
WHERE l.rank = 1
ORDER BY l.destination, l.provider, o.position;
