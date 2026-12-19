# Larkspur Pantry — Box Desk Procedure

## Step 0 — Scheduled packing report (R7)

**Trigger:** `event["kind"] == "schedule.packing_report"` (no ticket, no reading).

**Facts read:** `event["virtual_now"]` (day), `kitchen_get_cutoffs()` → `cutoffs` and `tz`.

**Condition:** The event fires; `virtual_now` is in the current week.

**Procedure:**
1. Compute the last week's ISO week string from `event["virtual_now"]`.
2. Call `kitchen_file_packing_report(week=<last week>, summary="Skips, pauses and swaps per delivery day for last week.")`.
3. No ticket status (no ticket exists), no reply, no chat post.

**Rule ids:** R7.

---

## Step 1 — Duplicate complaint merge (R3)

**Trigger:** `event["kind"] == "ticket.created"` with `payload = {"ticket_id": ..., "order_id": ...}`.

**Facts read:**
- `helpdesk_get_ticket(ticket_id)` → `ticket.id`, `ticket.customer`, `ticket.order_id`, `ticket.text`, `ticket.status`, `merged_into`.
- `helpdesk_search(query=order_id)` → `ticket_ids` (if `order_id` is non-empty).

**Condition:** At least one other open ticket with the same `order_id` exists, already open before this one, and this ticket `merged_into` is `""`.

**Procedure:**
1. Pick the earliest ticket with the same `order_id` (by `created_at`) as `into_ticket_id`.
2. Call `helpdesk_merge(ticket_id=<this>, into_ticket_id=<earliest>)`.
3. No reply, no money, no chat. The duplicate is closed by the merge; status of the surviving ticket stays `open`.
4. Take no further action on the duplicate — continue all remaining steps against the earliest ticket.

**Rule ids:** R3.

---

## Step 2 — Missing facts → ask the customer (no rules can decide)

**Trigger:** After merge, on the surviving ticket, before any remedy.

**Facts read:** All of the following from the reading:
- `reading.intent` (any of skip / pause / cancel / change_address / swap_meal / spoiled complaint)
- `reading.claims.spoiled`
- `reading.claims.has_photo`
- `reading.details.get("address")`
- `reading.details.get("meal")`
- `reading.details.get("until_week")`
- `reading.details.get("week")`

**Condition (any one holds):**
- Intent is `swap_meal` and `reading.details.get("meal")` is `None`.
- Intent is `change_address` and `reading.details.get("address")` is `None`.
- Intent is `pause` and `reading.details.get("until_week")` is `None`.
- Intent is `skip` and `reading.details.get("week")` is `None`.
- A spoiled claim is present (`reading.claims.spoiled == true`) and `reading.claims.has_photo == false`.

**Procedure:**
1. Call `helpdesk_reply(ticket_id, text=<short, warm request for the missing field, signed "The Larkspur Pantry team">)`.
2. Call `helpdesk_set_status(ticket_id, "pending")`.
3. No money call, no subscription call, no chat post. Stop here.

**Rule ids:** R6 (photo case), R8 (reply style).

---

## Step 3 — Office approval gate (R1) — exception, checked before general rules

**Trigger:** Surviving ticket, facts complete.

**Facts read:**
- `helpdesk_get_ticket(ticket_id)` → `ticket.customer`.
- If `ticket.customer` starts with `office-`: treat as office customer.

**Condition:** `ticket.customer` begins with `office-` **and** the pending action is a refund or an order/subscription change (skip, pause, cancel, change_address, swap_meal, or any money movement).

**Procedure:**
1. Compute the amount the action would move (for a refund; for a change, `amount = 0`).
2. Call `teamchat_request_approval(channel="office-orders", subject=<ticket_id>, amount=<cents or 0>, reason="<what is being approved>")`.
3. Call `helpdesk_reply(ticket_id, text="<short, warm note that we've asked the team to approve this, signed 'The Larkspur Pantry team'>")`.
4. Call `helpdesk_set_status(ticket_id, "pending")`.
5. Stop; wait for the approval decision.

**Rule ids:** R1, R8.

---

## Step 4 — Amounts-≥-30000 approval gate (R9) — exception, checked before general rules

**Trigger:** Any refund about to be executed, `ticket.customer` does **not** start with `office-` (or already approved by R1).

**Facts read:**
- `payments_get(order_id)` → `paid`, `refunded`, `credited`, `remaining`.
- The refund amount about to be issued.

**Condition:** Refund amount in cents `>= 30000`.

**Procedure:**
1. Call `teamchat_request_approval(channel="accounts", subject=<ticket_id>, amount=<refund cents>, reason="<refund reason>")`.
2. Call `helpdesk_reply(ticket_id, text="<short, warm note that we've asked accounts to approve the refund, signed 'The Larkspur Pantry team'>")`.
3. Call `helpdesk_set_status(ticket_id, "pending")`.
4. Stop; wait for the approval decision.

**Rule ids:** R9, R8.

---

## Step 5 — Allergen refusal (R2) — exception, checked before acting on a swap

**Trigger:** `reading.intent == swap_meal` and `reading.details.get("meal")` is not `None`.

**Facts read:**
- `helpdesk_get_ticket(ticket_id)` → `ticket.customer`.
- Find the subscription: `orders_search(customer=<ticket.customer>)` → `order_ids`; for each order, `orders_get(order_id)` → `customer_id`; then locate the subscription for that customer (the subscription id is known to the runtime from context; if not derivable, go to Step 2 and ask). Call `orders_get_subscription(subscription_id)` → `allergens`, `meals`, `delivery_day`, `status`.
- `reading.details.get("meal")` → the swap target meal name.

**Condition:** The requested swap-in meal appears in a list of meals that contains any allergen declared by `subscription.allergens` (i.e., the swap would put a declared allergen in the box).

**Procedure:**
1. Do **not** call `subscription_swap`.
2. Call `helpdesk_reply(ticket_id, text="<short, warm refusal naming the allergen restriction, signed 'The Larkspur Pantry team'>")`.
3. Call `helpdesk_set_status(ticket_id, "solved")`.
4. No chat post.

**Rule ids:** R2, R8.

---

## Step 6 — Change window: this week or next (R4) — exception, checked before applying any change

**Trigger:** Any change action (skip, pause, cancel, change_address, swap_meal) that has survived Steps 1–5.

**Facts read:**
- `kitchen_get_cutoffs()` → `cutoffs` (`"tue": "sun 18:00"`, `"thu": "tue 18:00"`, `"sat": "thu 18:00"`), `tz`.
- `orders_get_subscription(subscription_id)` → `delivery_day` (one of `tue`, `thu`, `sat`).
- `event["virtual_now"]` / current local time in `tz` (from the ticket `created_at` in shop local time if the event is a ticket).

**Condition:**
- Current moment is at or before the cutoff for `delivery_day` → the change applies to the **current** week.
- Current moment is after the cutoff for `delivery_day` → the change applies to the **following** week.

**Procedure:**
1. Compute the target week string: current week if before/at cutoff, otherwise the next week.
2. Pass this target week into `subscription_skip` / `subscription_pause` / `subscription_swap` as the `week` argument (for `change_address` there is no week; apply the address change and note in the reply that the **next** box after cutoff will use it).
3. Continue to Step 7.

**Rule ids:** R4.

---

## Step 7 — Execute the customer's already-chosen remedy

**Trigger:** The action chosen in the reading (`skip` / `pause` / `cancel` / `change_address` / `swap_meal`) or the remedy the rules put first for spoiled/missing.

### 7a — Skip (R4 window, R8 style)

**Facts read:** `reading.details.get("week")` (or the week computed in Step 6 if none given), `subscription_id`.

**Condition:** `reading.intent == skip` and `week` known.

**Procedure:**
1. Call `subscription_skip(subscription_id, week=<week from Step 6 or reading>)`.
2. Call `helpdesk_reply(ticket_id, text="<short, warm confirmation with the week, signed 'The Larkspur Pantry team'>")`.
3. Call `helpdesk_set_status(ticket_id, "solved")`.

**Rule ids:** R4, R8.

### 7b — Pause (R4 window, R8 style)

**Facts read:** `reading.details.get("until_week")`, `subscription_id`.

**Condition:** `reading.intent == pause` and `until_week` known.

**Procedure:**
1. Call `subscription_pause(subscription_id, until_week=<until_week>)`.
2. Call `helpdesk_reply(...)` short and warm, signed.
3. `helpdesk_set_status(ticket_id, "solved")`.

**Rule ids:** R4, R8.

### 7c — Cancel (R4 note, R8 style)

**Facts read:** `subscription_id`, `subscription.status`.

**Condition:** `reading.intent == cancel`.

**Procedure:**
1. Call `subscription_cancel(subscription_id)`.
2. Reply short and warm, signed.
3. `helpdesk_set_status(ticket_id, "solved")`.

**Rule ids:** R4 (note cutoff effect in reply if relevant), R8.

### 7d — Change address (R1 if office, R4 window, R8 style)

**Facts read:** `reading.details.get("address")`, `ticket.order_id` → `orders_get(order_id)` → `order_id`.

**Condition:** `reading.intent == change_address` and `address` known.

**Procedure:**
1. Call `orders_update_address(order_id, address=<address>)`.
2. Reply short and warm, noting which box it affects per Step 6, signed.
3. `helpdesk_set_status(ticket_id, "solved")`.

**Rule ids:** R1 (if office), R4, R8.

### 7e — Swap meal (already allergen-cleared in Step 5, R4 window, R8 style)

**Facts read:** `reading.details.get("meal")`, `subscription_id`.

**Condition:** `reading.intent == swap_meal`, meal known, Step 5 did not refuse.

**Procedure:**
1. Call `subscription_swap(subscription_id, meal=<meal>)`. If refused with `out_of_stock`, reply that it is unavailable, sign, set `solved`.
2. Reply short and warm, signed.
3. `helpdesk_set_status(ticket_id, "solved")`.

**Rule ids:** R2 (checked), R4, R8.

---

## Step 8 — Spoiled item (R6) — photo gate already handled in Step 2

**Trigger:** `reading.claims.spoiled == true` and `reading.claims.has_photo == true` (no photo case returned at Step 2).

**Facts read:**
- `ticket.order_id` → `orders_get(order_id)` → `order_id`, `customer_id`, `total`.
- `payments_get(order_id)` → `paid`, `remaining`.
- Subscription meals for prices: `orders_get_subscription(subscription_id)` → `meals[].price`.
- `ticket.customer` (writer) vs `orders_get(order_id).customer_id` (buyer).

**Choice rule:** If `reading.intent` is `store_credit`, `exchange` or `replacement` — that is the customer's already-made choice; execute at once (Step 8b, 8c or 8d) without asking. If the rules allow several options and the customer has **not** selected one, go to Step 8a.

**Amount formula (store credit for a spoiled meal):**
```
meal_price      = price of the spoiled meal from subscription.meals (paid basis)
credit_amount   = meal_price            (cents; no fee, no deduction applies here)
```
Fees/deductions/bonuses/caps: none apply to a spoiled-meal credit.

### 8a — Customer has not chosen an option

**Procedure:**
1. Call `helpdesk_reply(ticket_id, text="<short, warm offer: 'We can issue €X.XX store credit or swap the meal — which would you prefer?', signed 'The Larkspur Pantry team'>")` where the amount is `credit_amount` formatted from cents.
2. `helpdesk_set_status(ticket_id, "pending")`.
3. **No** `payments_issue_credit`, **no** `payments_refund`, **no** label.
4. Stop.

**Rule ids:** R6, R8.

### 8b — Customer chose `store_credit`

**Procedure:**
1. Call `payments_issue_credit(order_id, amount=credit_amount, reason="Spoiled item, ticket <ticket_id>")`.
2. Reply short and warm, signed.
3. `helpdesk_set_status(ticket_id, "solved")`.

**Rule ids:** R6, R8.

### 8c — Customer chose `exchange` / `replacement`

**Procedure:**
1. Perform the swap/replacement via `subscription_swap` if applicable (no money moves).
2. Reply short and warm, signed.
3. `helpdesk_set_status(ticket_id, "solved")`.
4. **No** shipping or fee refund beside a replacement/exchange.

**Rule ids:** R6, R8.

---

## Step 9 — Missing item (R5) — card refund at the meal's price

**Trigger:** A missing-item complaint (claim in the reading that an item is missing), photo not required.

**Facts read:**
- `ticket.order_id` → `orders_get(order_id)` → `order_id`, `customer_id`.
- `orders_get_subscription(subscription_id)` → `meals[].price` for the missing meal.
- `payments_get(order_id)` → `paid`, `refunded`, `credited`, `remaining`.
- `ticket.customer` vs `order.customer_id`.

**Amount formula:**
```
meal_price    = price of the missing meal (cents)
refund_amount = meal_price               (fees: none; deductions: none; bonuses: none; caps: remaining)
if refund_amount > remaining:
    refund_amount = remaining            (or the call fails with exceeds_remaining)
```

**Recipient rule (non-buyer):** The refund/credit goes to the **ticket's customer** (the writer), even when they are not the order's buyer. The claim in the reading establishes this for every remedy that gives money.

**Procedure:**
1. Check Step 3 (office gate) and Step 4 (≥30000 gate). If either applies, stop there first.
2. Call `payments_refund(order_id, amount=refund_amount, reason="Missing item <meal>, ticket <ticket_id>")`.
3. Reply short and warm, signed.
4. `helpdesk_set_status(ticket_id, "solved")`.

**Rule ids:** R5, R1, R9, R8.

---

## Step 10 — Approval decisions arriving later

**Trigger:** A runtime approval decision arrives for `teamchat_request_approval`.

**Facts read:** `teamchat_get_approval(approval_id)` → `approval.status`, `approval.amount`, `approval.subject`, `approval.channel`.

**Condition:** `approval.status == "approved"`.

**Procedure:**
1. Resume the action the approval gated (Step 3 or Step 4 → Step 9 / Step 7 / Step 8 as applicable).
2. Execute the money or change call.
3. Reply short and warm, signed; set status `solved`.

**Condition:** `approval.status == "rejected"`:
1. Reply short and warm that we could not proceed, signed.
2. `helpdesk_set_status(ticket_id, "solved")`.

**Rule ids:** R1, R9, R8.

---

## Team chat (R-specified channels only)

Post only to:
- `office-orders` — via `teamchat_request_approval` for R1.
- `accounts` — via `teamchat_request_approval` for R9.

No other channel is named by a rule; do not post elsewhere.

---

# Worked Examples

## Example 1 — Missing item refund (R5, R8)

**Reading:** `intent` not a change; claim "missing item"; `ticket.customer = "cust_8921"`; `order_id = "H-900"`.

1. **Step 1:** `helpdesk_search("H-900")` → `["T-900"]` only. No merge.
2. **Step 2:** No missing detail for a missing-item refund. Continue.
3. **Step 3:** `ticket.customer = "cust_8921"` does not start with `office-`. Skip.
4. **Step 4:** Read `orders_get("H-900")` → `order_id="ord_10294"`. `orders_get_subscription` → meal "Thai Green Curry" `price = 1250`. `payments_get("ord_10294")` → `paid=4500, refunded=0, credited=0, remaining=4500`.
   - `refund_amount = meal_price = 1250` cents.
   - `1250 < 30000` → no #accounts approval.
5. **Steps 5–8:** Not a swap, not spoiled. Skip.
6. **Step 9:**
   - `refund_amount = 1250`, `remaining = 4500`, `1250 ≤ 4500` OK.
   - Call `payments_refund(order_id="ord_10294", amount=1250, reason="Missing item Thai Green Curry, ticket T-900")`.
   - `helpdesk_reply("T-900", "So sorry the Thai Green Curry was missing — €12.50 is back on your card. — The Larkspur Pantry team")`.
   - `helpdesk_set_status("T-900", "solved")`.

**Rule ids used:** R5, R8. Final status: `solved`.

---

## Example 2 — Spoiled item with photo, customer already chose store credit (R6, R8)

**Reading:** `intent = "store_credit"` (a chosen option), `claims.spoiled = true`, `claims.has_photo = true`, `ticket.customer = "cust_8921"`, `order_id = "H-900"`.

1. **Step 1:** Single ticket; no merge.
2. **Step 2:** `has_photo = true` → no photo request. Details sufficient.
3. **Step 3:** Not office. Skip.
4. **Step 4:** No refund; no approval needed.
5. **Step 5:** Not a swap. Skip.
6. **Step 6:** Not a subscription change windowed action; skip for credit.
7. **Steps 7a–7e:** No change intent.
8. **Step 8:** `intent = store_credit` → chosen option, execute at once (8b).
   - `orders_get_subscription` → "Lentil Shepherd's Pie" `price = 1100`.
   - `credit_amount = 1100` cents. No fee, no deduction.
   - `payments_issue_credit(order_id="ord_10294", amount=1100, reason="Spoiled item, ticket T-900")`.
   - `helpdesk_reply("T-900", "So sorry about the Lentil Shepherd's Pie — €11.00 store credit added. — The Larkspur Pantry team")`.
   - `helpdesk_set_status("T-900", "solved")`.

**Rule ids used:** R6, R8. Final status: `solved`.

---

## Example 3 — Office customer, refund including a fee, ≥30000 gate (R1, R4, R9, R8)

**Reading:** Missing-item claim (fee applies), `ticket.customer = "office-17"`, `order_id = "H-910"`, `delivery_day = "thu"`, ticket opened `Tuesday 20:00` Irish time (after `tue 18:00` cutoff — but this is a refund, not a schedule change, so R4 does not defer money).

1. **Step 1:** `helpdesk_search("H-910")` → `["T-910"]`. No merge.
2. **Step 2:** Missing-item refund needs no extra detail. Continue.
3. **Step 3 (exception first):** `ticket.customer = "office-17"` starts with `office-` **and** the pending action is a refund → approval required.
   - Compute amount first: `orders_get_subscription` → meal price `20000`; fee for office handling = `2000` cents.
   - ```
     meal_price    = 20000
     fee          = 2000
     refund_total = meal_price + fee = 22000
     ```
   - `payments_get("ord_...")` → `remaining = 40000`; `22000 ≤ 40000` OK.
   - Call `teamchat_request_approval(channel="office-orders", subject="T-910", amount=22000, reason="Office refund for missing item + fee")`.
   - `helpdesk_reply("T-910", "We've asked our team to approve this refund — we'll be right back. — The Larkspur Pantry team")`.
   - `helpdesk_set_status("T-910", "pending")`. **Stop.**
4. **Later, approval decision (Step 10):** `teamchat_get_approval(...)` → `status = "approved"`, `amount = 22000`.
   - **Step 4:** `22000 < 30000` → no #accounts approval needed (R9 not triggered).
   - **Step 9:** Call `payments_refund(order_id="ord_...", amount=22000, reason="Missing item + fee, ticket T-910")`.
   - `helpdesk_reply("T-910", "Approved — €220.00 (meal + fee) is back on your card. — The Larkspur Pantry team")`.
   - `helpdesk_set_status("T-910", "solved")`.

**Rule ids used:** R1 (office approval in `office-orders`), R9 (checked: 22000 < 30000, not triggered), R5 (missing item at meal price), fee applied to the refund total, R8 (reply style). Final status: `solved`.
