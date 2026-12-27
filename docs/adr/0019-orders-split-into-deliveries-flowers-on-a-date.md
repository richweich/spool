# ADR-0019: Orders split into deliveries; flowers arrive on a chosen date

Date: 2026-12-26. Status: accepted, built the same day.

## Context
Every order had one shipment holding every item. Flowers are delivered by a local florist on a
day the customer picks; a keepsake goes by carrier and takes days. One box can't do both, and
the fulfillment simulator (S3, next) moves each shipment on its own schedule.

## Decision
- **Split by how items travel.** Flowers go in a `flowers` shipment with a `delivery_date`;
  everything else in a `parcel`. Both go to the order's one address with the same gift card.
  Each is a shipment at ADR-0010's flat price per zone, so a mixed cart pays shipping twice. The
  quote and checkout share one plan (`cart_api.plan_deliveries`), so they can't disagree, and the
  quote says how many deliveries there are (`deliveries`).
- **Flower dates per country** (`shipping.py`): the earliest is 1 day ahead (2 in PH, IN, BR),
  moved past a Sunday where florists don't open on Sundays (all but US, CA, JP, SG, AU); the
  latest is 60 days ahead. Counted from today's date (UTC) on the injected clock. The quote
  returns the window (`flower_window`), the web offers a date inside it (the earliest by
  default), and checkout checks the chosen day again: missing, too soon, too far and closed days
  are refused with the reason.
- The database keeps a date on flowers only (`shipments_delivery_date_only_for_flowers`).
- E-gift cards ride in the parcel until S4 sends them by email.

## Alternatives
- **Split, but charge shipping once per order.** Friendlier, but breaks ADR-0010's one rule (a
  price per shipment) and needs another for which zone's price applies.
- **One shipment, everything on the flower date.** Least work, but keepsakes would be delivered
  by a florist and the simulator couldn't give them real transit times.

## Consequences
- The trade-off I stated: **A, two deliveries really cost more.**
- Orders before this migration keep one `parcel` shipment, flowers included, with no date.
- The shipment state machine (`(you)`) and the fulfillment simulator get two kinds of shipment:
  a parcel with carrier transit times, flowers that arrive on their date.
- "Today" in UTC can be a day off the recipient's local date; the lead time of at least a day
  absorbs it.
- Countries carry their name as it reads in a sentence (`in_sentence`: "the Philippines"), used
  by the date messages and the web.
