# ADR-0010: Sixteen countries, flat shipping by zone, no tax or address verification

- **Status:** Accepted
- **Date:** 2026-12-10
- **Phase:** S2 - Cart and checkout

## Context
Checkout needs to know where Spool ships and what shipping costs. The store exists to generate
realistic fraud data, not to be a real shop: what matters is that international orders are
normal (long-distance couples), that ship countries vary enough for country features to mean
something, and that totals are computed on the server and reproducible. Weights, carriers, taxes
and address validation add work without adding a fraud pattern.

## Decision
- **Sixteen supported countries**, defined in code (`store_api/shipping.py`, like the catalog) and
  enforced by a CHECK on `addresses.country`: US, CA, MX, GB, IE, FR, DE, NL, ES, IT, PH, JP, SG,
  IN, AU, BR. The store is US-based and prices in USD.
- **Flat price per shipment by zone:** US $6, Canada and Mexico $14, Europe $18, Asia-Pacific and
  Brazil $22. Not per item, no free-shipping threshold, no express yet (S3 adds delivery options).
- **No tax** and **no address verification.** Production would use Stripe Tax and an address API.
- **Addresses are immutable.** Changing one means deleting it and adding a new one, so
  `created_at` stays honest for "address added in the last day".
- **`normalized_hash`** is an HMAC (`identifier_hmac_key`, as for emails) of the address with case,
  punctuation and spacing normalized and **without the recipient's name**, so one forwarding
  address used under many names still counts as one place.

## Alternatives considered
- **Ship anywhere (all ISO countries):** more realistic, but most countries would never appear in
  the simulator, and per-country rules (flower delivery, transit times in S3) need a finite list.
- **Per-item or weight-based shipping:** real stores do it; here it only makes totals harder to
  check by eye.
- **Editable addresses (PATCH):** what customers expect, but an edited address keeps an old
  `created_at` under new content, which a fraudster would use to dodge "new address" signals.
- **Plain SHA-256 for the address hash:** addresses are low-entropy; anyone with a list of
  addresses could hash it and reverse ours. The key prevents that.

## Consequences
- Adding a country is a code change plus a migration replacing the CHECK constraint.
- Shipping totals are trivially predictable, which makes checkout tests and review easy.
- Customers can't fix a typo in place; the UI offers delete and re-add.
