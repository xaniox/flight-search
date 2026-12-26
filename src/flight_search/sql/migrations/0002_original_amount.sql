-- What the vendor charges in its own currency, as Google shows it beside price.
-- Both NULL: the vendor charges price itself, or the offer is from before this step.
ALTER TABLE market_vendor_offer ADD COLUMN original_amount REAL
  CHECK (original_amount IS NULL OR original_amount >= 0);
ALTER TABLE market_vendor_offer ADD COLUMN original_currency TEXT
  CHECK ((original_currency IS NULL) = (original_amount IS NULL));
