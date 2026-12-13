-- name: insert_roundtrip_fetch(origins, destinations, out_day, ret_day, settings, fetched_at, price)!
INSERT INTO roundtrip_fetch (origins, destinations, out_day, ret_day, settings, fetched_at, price)
VALUES (:origins, :destinations, :out_day, :ret_day, :settings, :fetched_at, :price);

-- name: latest_roundtrip_fetch(origins, destinations, out_day, ret_day, settings, oldest)^
-- The newest fare fetch not older than oldest; its price is NULL without a fare.
SELECT price
FROM roundtrip_fetch
WHERE origins = :origins
  AND destinations = :destinations
  AND out_day = :out_day
  AND ret_day = :ret_day
  AND settings = :settings
  AND fetched_at >= :oldest
ORDER BY fetched_at DESC, id DESC
LIMIT 1;
