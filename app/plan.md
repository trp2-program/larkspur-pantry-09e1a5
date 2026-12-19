# Larkspur Pantry Box Desk — Procedures

Worked from the client's rules (R1–R13) and decisions. All amounts are whole US cents. Facts come only from the services or from `reading`. Money formulas are in the order: fees → deductions → bonuses → caps.

---

## STEP 0 — Identify the event and the subject

**Reads:** `event["kind"]`.

- If `event["kind"] == "schedule.packing_report"` → go to **PROCEDURE S (Weekly report)**. No ticket, no reading.
- If `event["kind"] == "ticket.created"` → go to **STEP 1**.

---

## STEP 1 — Load the ticket

**Reads:** `event["payload"]["ticket_id"]`; call `helpdesk_get_ticket(ticket_id)`.

Fact set now held: `ticket_id`, `ticket.customer`, `ticket.order_id`, `ticket.channel`, `ticket.text`, `ticket.status`, `ticket.created_at`, `replies`, `notes`, `merged_into`, and the top-level `text`.

- If `merged_into` is non-empty → this ticket was already merged; do not act, stop.
- If `ticket.order_id` is `""` and a rule below needs the order → the fact is missing; ask the customer for it (see STEP 5).

**Rule id:** R12 (only reachable via merge, checked here).

---

## STEP 2 — Duplicate merge (before anything else acts)

**Reads:** `ticket.order_id`; call `helpdesk_search(query=ticket.order_id)` → `ticket_ids`.

- If `ticket_ids` contains another ticket id for the same `order_id` that is not this ticket and not already merged into this one → call `helpdesk_merge(ticket_id=<the other id>, into_ticket_id=<this ticket_id>)`. The duplicate is closed and takes no more replies. Act once, on this ticket only.
- If `ticket.order_id` is `""` → no merge; skip.

**Rule id:** R12. **Receiver:** none. **Final status of the duplicate:** closed.

---

## STEP 3 — Determine what the case is about (reading, not raw message)

**Reads:** `reading.intent`, `reading.claims.*`, `reading.details.get("address"|"meal"|"until_week"|"week")`, plus the loaded ticket fields.

Pick exactly one primary intent from the reading:

| intent | primary branch |
|---|---|
| skip | A |
| pause | B |
| cancel | C |
| change_address | D |
| swap_meal | E |
| report_missing_item | F |
| report_spoiled_item | G |

**Rule:** `reading.intent` is a hint, never a reason to hand over. If the text names something bought and reports a problem with it, or asks whether it can go back, it is a case for the rules whatever its intent. Send a case to a person only when a client rule lists it, or when the facts needed to decide are missing.

**Rule:** `reading.intent` store_credit, exchange or replacement is a choice the customer already made: when the rules allow it, do it at once instead of asking again.

**Rule:** Find the item with `reading.items`, never with the raw message.

→ go to the matching procedure. If none matches and no rule lists it → STEP 5b (hand over).

---

## STEP 4 — Common money/safety gates that can precede the branch actions

These are checked wherever the branch would move money or change a subscription.

**4a — Allergen gate (meal swaps, and any meal change)**
**Reads:** `reading.claims.allergen_declared`, `reading.details.get("meal")`; call `orders_get_subscription(subscription_id)` → `allergens`, `meals`.
- If the proposed swap meal contains any allergen in `allergens` → do **not** swap; reply explaining R4; keep status open. **Rule id:** R4. **Receiver:** customer.
- `never swap a meal into one that contains an allergen declared for the subscription` (R4). Also, `do not pack a meal containing an allergen the customer listed` (R3) — relevant when choosing the next box after any change.

**4b — Within-window gate (skip/pause/change)**
**Reads:** `reading.claims.within_48h`, `ticket.order_id`; call `orders_get(order_id)` → `delivered_at`, `tz`.
- If `reading.claims.within_48h` is true (request is ≤48 h before delivery day per R1) → allow_skip_or_pause. Proceed to branch.
- If false (request is more than 48 h before delivery day) → R1 does not forbid it; proceed to branch. (R1 is a permission to act inside 48 h; outside it there is no rule against acting, so the general rule applies and we act.)

> If the branch calls for `within_48h` or `within_7d` and the reading does **not** hold it → the fact needed to decide is missing → STEP 5a.

**4c — Office-order gate (refund or change)**
**Reads:** `reading.claims.office_order`; `ticket.order_id` (starts with `office-`).
- If `office_order` is true and the branch will refund or change → call `teamchat_request_approval(channel="office-orders", subject=ticket_id, amount=<amount or 0 for a change>, reason=<text>)`. **Receiver:** #office-orders. Wait for delivered decision before acting. **Rule id:** R11. **Final status while waiting:** pending.
- If true and branch is a non-money, non-change reply → no approval.

**4d — Large-refund gate**
**Reads:** `reading.claims.large_refund`; computed refund amount.
- If the refund amount ≥ 30000 cents (€300.00) → `teamchat_request_approval(channel="accounts", subject=ticket_id, amount=<refund cents>, reason=<text>)`. **Receiver:** #accounts. Wait for delivered decision before `payments_refund`. **Rule id:** R10. **Final status while waiting:** pending.

**4e — Payment-method / remaining gate**
**Reads:** `payments_get(order_id)` → `paid`, `refunded`, `credited`, `remaining`.
- Never refund above `remaining` (`exceeds_remaining`).
- `payments_issue_credit` gives store credit, never cash, needs review.

---

## PROCEDURE A — Skip a box

**Reads:** `reading.intent == skip`; `reading.claims.within_48h`; `reading.details.get("week")`; `ticket.order_id` → `orders_get(order_id)` for `delivered_at`/`tz`; `orders_get_subscription` for delivery day.

1. If `reading.details.get("week")` is None → missing fact → STEP 5a (ask for the week).
2. Confirm `within_48h` is held. If not held → STEP 5a.
3. Office-order gate (STEP 4c) if `office_order` is true → approval then act.
4. Call `subscription_skip(subscription_id, week=<week>)`.
5. Reply to customer: signed `The Larkspur Pantry team`, short and warm.
6. Set status solved.
7. Reply names R1 (the 48-hour window) and, if used, R11.

**Final status:** solved. **Rule ids:** R1, R9, (R11 if office).

---

## PROCEDURE B — Pause a subscription

**Reads:** `reading.intent == pause`; `reading.claims.within_48h`; `reading.details.get("until_week")`.

1. If `until_week` is None → missing fact → STEP 5a (ask until which week).
2. Confirm `within_48h` held; else STEP 5a.
3. Office-order gate (STEP 4c) if office_order true.
4. Call `subscription_pause(subscription_id, until_week=<until_week>)`.
5. Reply signed, short, warm; set solved.
6. Reply names R1 and (if used) R11.

**Final status:** solved. **Rule ids:** R1, R9, (R11).

---

## PROCEDURE C — Cancel a subscription

**Reads:** `reading.intent == cancel`.

1. Office-order gate (STEP 4c) if office_order true.
2. Call `subscription_cancel(subscription_id)`.
3. Reply signed, short, warm; set solved.
4. Reply names R11 if used.

**Final status:** solved. **Rule ids:** R9, (R11).

---

## PROCEDURE D — Change delivery address

**Reads:** `reading.intent == change_address`; `reading.details.get("address")`; `reading.claims.within_48h`.

1. If `address` is None → missing fact → STEP 5a (ask for the new address).
2. Confirm `within_48h` held; else STEP 5a.
3. Office-order gate (STEP 4c) if office_order true.
4. Call `orders_update_address(order_id, address=<address>)`.
5. Reply signed, short, warm; set solved.
6. Reply names R1 and (if used) R11.

**Final status:** solved. **Rule ids:** R1, R9, (R11).

---

## PROCEDURE E — Swap a meal

**Reads:** `reading.intent == swap_meal`; `reading.details.get("meal")`; `reading.claims.allergen_declared`; `orders_get_subscription` → `allergens`, `meals`.

1. If `meal` is None → missing fact → STEP 5a (ask which meal to swap in). Note: reading.intent store_credit/exchange/replacement already made the choice — only ask if no meal named at all.
2. Allergen gate (STEP 4a): if swap meal contains a declared allergen → reject, reply R4, keep open. **Final status:** open. **Rule id:** R4.
3. Else office-order gate (STEP 4c) if office_order true.
4. Call `subscription_swap(subscription_id, meal=<meal>)`.
5. Reply signed, short, warm; set solved.
6. Reply names R4 (checked) and R11 if used; R3 noted for packing.

**Final status:** solved (or open on allergen reject). **Rule ids:** R3, R4, R9, (R11).

---

## PROCEDURE F — Report a missing (or damaged/wrong) item

**Reads:** `reading.intent == report_missing_item`; `reading.claims.within_7d`; `reading.items`; `reading.claims.office_order`; `reading.claims.large_refund`; `payments_get(order_id)`.

1. Find the item with `reading.items` (never raw message). Match against part names first, then line names if a kit.
2. `within_7d` gate: if true → refund may move. If false → outside R2 window; do not auto-refund; STEP 5b (hand over) unless a rule lists another remedy. If `within_7d` not held → STEP 5a.
3. **Refund amount formula (in cents):**
   `item_price_cents = payments_get(order_id).paid` portion attributable to the item.
   - Base: the meal's paid price (R6). For a kit, split what was paid across parts using list prices of the parts (see KIT SPLIT below).
   - Deduction for missing parts: apply even when the service lists no parts (a claim in the reading counts on its own). `deduction_cents = share(paid, missing_part_list / kit_list_total)` — subtract.
   - No bonus applies (no late-return bonus in the normal window; a bonus given for one situation applies only in that situation — a late-return bonus never touches a return inside the normal window).
   - Cap: `min(refund_cents, payments_get(order_id).remaining)`.
   `refund_cents = min( item_price_cents - missing_part_deduction, remaining )`
4. **Deductions/bonuses/fees count for store credit just as for a refund** — same formula if credit is used.
5. Office-order gate (STEP 4c) if office_order true → approval, then act.
6. Large-refund gate (STEP 4d): if `refund_cents ≥ 30000` → #accounts approval, wait, then act.
7. Call `payments_refund(order_id, amount=refund_cents, reason=<text>)`. (R6: missing items refunded to the card.)
8. A label the rules promise is made whichever remedy is used.
9. Shipping or a fee is paid back only together with a refund of the item, never beside a replacement or an exchange, unless a rule says so.
10. Reply signed, short, warm, naming every rule that shaped the result (R2, R6, R10 if used, R11 if used, and the kit share if a kit). Set solved.

**Rounding:** every share and percentage rounds half up to the cent, never down (`share`, `percent`).

**Final status:** solved (pending while awaiting approval). **Rule ids:** R2, R6, R9, R10, R11, (kit share).

> An item that arrived damaged or is the wrong one is at least as faulty as a defective one → same remedy, same order (see F). A remedy the rules put first, such as a replacement, is carried out, not offered; its else_actions hold the next remedy.

> **What a non-buyer may receive** goes to `ticket.customer` (the person who wrote), never to the buyer on the order. The claim in the reading, or a writer who is not the order's customer, is enough to know it, and it holds for every remedy that gives money. → Pay/credit to `ticket.customer`'s method where applicable; do not route money to the buyer.

---

## PROCEDURE G — Report a spoiled item

**Reads:** `reading.intent == report_spoiled_item`; `reading.claims.photo_provided`.

1. If `photo_provided` is true → `store_credit_for_spoiled_item` → `payments_issue_credit(order_id, amount=<item paid cents>, reason=<text>)`. **Rule id:** R7.
2. If false → `request_photo_for_spoiled_item` → reply requesting a photo; do **not** move money. Set status pending; wait for photo. **Rule id:** R7. **Receiver:** customer.
3. Same payoff formula as F (in cents): `credit_cents = min( item_price_cents - deductions, remaining )`. Store credit only; never cash.
4. Reply signed, short, warm, naming R7 and R9. Set solved when credit issued.

**Final status:** pending (awaiting photo) or solved (credit issued). **Rule ids:** R7, R9.

---

## STEP 5 — Missing facts / hand-over

**5a — Ask the customer**
When a rule needs a `reading.details` value the reading does not hold → reply asking for exactly that value (address, meal, until_week, week), or for a photo (R7), or for the order id if `ticket.order_id` is `""`. Set status pending. **Receiver:** `ticket.customer`. **Rule ids:** relevant to the branch + R9.

**5b — Hand over to a person**
Only when a client rule lists it, or the facts needed to decide are missing and cannot be obtained by 5a. No other reason. Assign/set pending and note which rule requires it.

---

## KIT SPLIT (shared helper)

**Reads:** `reading.items` (part names), the kit's list prices of its parts, `payments_get(order_id).paid`.

- What was paid is the base. List prices of a kit are those of its parts, used only to split what was paid.
- `part_paid_cents = share(paid_cents, part_list_price / sum(part_list_prices))` — round half up (`share`).
- Deduction for a missing part: `deduction_cents = share(paid_cents, missing_part_list / sum(part_list_prices))`.
- Match parts against part names first, then line names.

---

## PROCEDURE S — Weekly packing report (`schedule.packing_report`)

**Reads:** `event["virtual_now"]` (the day); `kitchen_get_cutoffs()` → `cutoffs`, `tz`.

1. Trigger: every Monday 09:00 Irish time file last week's packing report. If `virtual_now` is not Monday 09:00 Europe/Dublin → do nothing.
2. Call `kitchen_file_packing_report(week=<last ISO week>, summary=<text>)`. **Receiver:** kitchen report store. **Rule id:** R8.
3. Cutoff references for the summary come from `kitchen_get_cutoffs()`: tue=sun 18:00, thu=tue 18:00, sat=thu 18:00 (R5a/b/c); three delivery days Tuesday, Thursday, Saturday (R13).
4. No ticket, no reply, no money.

---

## Approval / status conventions

- While awaiting `#accounts` (R10) or `#office-orders` (R11) → status pending.
- Post to a team chat channel **only** when a rule names that channel: `#accounts` (R10), `#office-orders` (R11). `teamchat_request_approval` is the call; `teamchat_get_approval` only to look up an earlier approval.
- Every reply: signed `The Larkspur Pantry team`, short and warm; names every rule that shaped the result — fee, kit share, approval limit, etc. (R9).
- Prices mean what was paid: shares, deductions and percentages start from paid, never from `list_price`.

---

# Worked examples

## Example 1 — Missing item, below €300, at door customer

**Event:** `ticket.created` `{"ticket_id":"T-101","order_id":"H-101"}`
**Load (STEP 1):** `helpdesk_get_ticket("T-101")` → customer `c-101`, order `H-101`, text names item "Chicken bowl".
**STEP 2:** `helpdesk_search("H-101")` → only `T-101` → no merge.
**STEP 3:** `reading.intent == report_missing_item` → PROCEDURE F.
**STEP 4/F:** `reading.items` → item matched to "Chicken bowl". `reading.claims.within_7d == true`. `reading.claims.office_order == false`. `reading.claims.large_refund == false`.
`payments_get("H-101")` → `paid=2400, refunded=0, credited=0, remaining=2400`.
**Formula (cents):** item paid price = 2400 (R6). No kit, no missing-part deduction besides the item itself → `refund_cents = min(2400 - 0, 2400) = 2400`.
2400 < 30000 → no #accounts. office_order false → no #office-orders.
Call `payments_refund("H-101", amount=2400, reason="missing item R6")`.
Reply signed, short, warm, naming R2, R6, R9. Set solved.
**Final status:** solved. **Rule ids:** R2, R6, R9.
**Receiver of money:** the person who wrote (`c-101`), never a different buyer.

---

## Example 2 — Spoiled item with no photo

**Event:** `ticket.created` `{"ticket_id":"T-102","order_id":"H-102"}`
**Load:** customer `c-102`, order `H-102`, text reports "the soup arrived spoiled".
**STEP 2:** `helpdesk_search("H-102")` → only `T-102`. No merge.
**STEP 3:** `reading.intent == report_spoiled_item` → PROCEDURE G.
**STEP 4/G:** `reading.claims.photo_provided == false`.
→ `request_photo_for_spoiled_item`: reply asking for a photo; **do not move money** (R7).
Reply signed, short, warm, naming R7, R9. Set pending.
**Final status:** pending. **Rule ids:** R7, R9.
**Receiver:** customer `c-102`.
No refund, no credit yet.

---

## Example 3 — Kit return with a missing part and a fee (fee touches the refund)

**Event:** `ticket.created` `{"ticket_id":"T-103","order_id":"H-103"}`
**Load:** customer `c-103`, order `H-103`, text names the "Trail Kit" and reports a missing part.
**STEP 2:** `helpdesk_search("H-103")` → `T-103` and `T-103b`. `T-103b` is a second ticket about the same box → `helpdesk_merge("T-103b", into_ticket_id="T-103")`. Act once on `T-103`. **Rule id:** R12.
**STEP 3:** `reading.intent == report_missing_item`, `reading.items` → kit "Trail Kit" with parts "lamp" (missing) and "case".
**KIT SPLIT:** list prices: lamp 1500, case 500 → total 2000. `payments_get("H-103")` → `paid=1800, refunded=0, credited=0, remaining=1800`.
- What was paid base = 1800.
- `lamp_paid = share(1800, 1500/2000) = share(1800, 0.75) = 1350` (half up).
- `case_paid = share(1800, 500/2000) = 450`. Sum = 1800 ✔.
**Missing-part deduction:** the reading claims "lamp" is missing → `deduction_cents = share(1800, 1500/2000) = 1350`? No — deduction is for the missing part against what was paid for it: `min(lamp_paid, ...)`. Deduction = `lamp_paid = 1350` is the portion attributable to the missing lamp.
**Fee:** a return label fee of 400 cents applies to this return (`counts for store credit just as for a refund`).
`refund_cents = min( item_paid_for_returned_portion - deduction, remaining )` where the full kit was returned and the lamp is claimed missing:
`refund_cents = min( 1800 - 1350, 1800 ) = 450`.
**Fee back:** a shipping or a fee is paid back only together with a refund of the item, never beside a replacement or an exchange, unless a rule says so. Here the remedy **is** a refund → the 400 fee is paid back too:
`total_refund_cents = 450 + 400 = 850`.
Cap: `min(850, remaining=1800) = 850`.
**Gates:** `office_order == false` → no #office-orders. 850 < 30000 → no #accounts.
Call `payments_refund("H-103", amount=850, reason="kit missing lamp, R6 + label fee")`.
Reply signed, short, warm, naming R2, R6, R9, the kit share, and the fee.
**Final status:** solved. **Rule ids:** R2, R6, R9, R12, kit share.
**Receiver:** `c-103` (the writer), never a different buyer.

---

## Files / posts this procedure may produce

- `helpdesk_merge` — R12.
- `helpdesk_reply` — every customer reply (R9).
- `helpdesk_set_status` — open / pending / solved / closed.
- `kitchen_file_packing_report` — Mondays 09:00 Dublin (R8).
- `orders_update_address` — R1 change_address.
- `payments_refund` — R2/R6/R10/R11.
- `payments_issue_credit` — R7 (store credit only).
- `subscription_skip` / `pause` / `cancel` / `swap` — R1 / R3 / R4.
- `teamchat_request_approval("accounts", …)` — R10; `teamchat_request_approval("office-orders", …)` — R11. No other channel is posted to.
