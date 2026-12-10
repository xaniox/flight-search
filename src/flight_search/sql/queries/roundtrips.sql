-- name: insert_roundtrip_fetch(origins, destinations, depart_day, return_day, settings, fetched_at, price)!
INSERT INTO roundtrip_fetch (origins, destinations, depart_day, return_day, settings, fetched_at, price)
VALUES (:origins, :destinations, :depart_day, :return_day, :settings, :fetched_at, :price);

-- name: latest_roundtrip_fetch(origins, destinations, depart_day, return_day, settings, oldest)^
-- The newest fare fetch not older than oldest; its price is NULL without a fare.
SELECT price
FROM roundtrip_fetch
WHERE origins = :origins
  AND destinations = :destinations
  AND depart_day = :depart_day
  AND return_day = :return_day
  AND settings = :settings
  AND fetched_at >= :oldest
ORDER BY fetched_at DESC, id DESC
LIMIT 1;
