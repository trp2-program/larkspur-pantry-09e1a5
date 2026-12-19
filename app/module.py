from datetime import datetime, timedelta

from runtime.contract import Action, Decision
from runtime.helpers import flat, find, usd, moment, next_weekly, best_match
from runtime.world import WorldError

SIGN = "The Larkspur Pantry team"
OFFICE_PREFIX = "office-"
AIFEE_THRESHOLD = 2000      # R5: over EUR 20.00 (2000 cents) needs approval in #accounts
ACCOUNTS_THRESHOLD = 30000  # R9: EUR 300.00 or more


# ---------------------------------------------------------------- text / facts

def customer_text(event, read):
    if event.get("kind") != "ticket.created":
        return None
    try:
        answer = read("helpdesk_get_ticket", ticket_id=event["payload"]["ticket_id"])
    except WorldError:
        return None
    return answer.get("text") if isinstance(answer, dict) else None


def fetch(event, reading, read):
    if event.get("kind") == "schedule.packing_report":
        try:
            cut = read("kitchen_get_cutoffs")
        except WorldError:
            cut = {}
        return {"cutoffs": flat(cut) if isinstance(cut, dict) else {}}

    payload = event.get("payload") or {}
    ticket_id = payload.get("ticket_id")
    order_id = payload.get("order_id") or ""

    try:
        t_answer = read("helpdesk_get_ticket", ticket_id=ticket_id)
    except WorldError:
        t_answer = {}
    t_answer = flat(t_answer) if isinstance(t_answer, dict) else {}
    ticket = t_answer.get("ticket") if isinstance(t_answer.get("ticket"), dict) else t_answer
    ticket = ticket or {}
    customer = ticket.get("customer") or ""
    t_order = ticket.get("order_id") or order_id or ""

    # duplicates for merge (R3)
    others = []
    if t_order:
        try:
            found = read("helpdesk_search", query=t_order)
            ids = flat(found).get("ticket_ids") or []
        except WorldError:
            ids = []
        for other_id in ids:
            if other_id == t_answer.get("ticket_id", ticket_id):
                continue
            try:
                o_answer = flat(read("helpdesk_get_ticket", ticket_id=other_id))
            except WorldError:
                continue
            o_ticket = o_answer.get("ticket") if isinstance(o_answer.get("ticket"), dict) else o_answer
            o_ticket = o_ticket or {}
            if (o_ticket.get("order_id") or "") == t_order and not o_answer.get("merged_into"):
                others.append(
                    {"ticket_id": other_id, "created_at": o_ticket.get("created_at") or ""}
                )
    others.sort(key=lambda t: t["created_at"])

    # order
    order = None
    if t_order:
        try:
            order = flat(read("orders_get", order_id=t_order))
        except WorldError:
            order = None
    order = order or {}

    # subscription
    subscription = {}
    sub_id = find("subscription_id", order) or find("subscription_id", t_answer)
    if not sub_id and customer:
        try:
            ids = flat(read("orders_search", customer=customer)).get("order_ids") or []
        except WorldError:
            ids = []
        for oid in ids:
            try:
                o = flat(read("orders_get", order_id=oid))
            except WorldError:
                continue
            found_sub = find("subscription_id", o)
            if found_sub:
                sub_id = found_sub
                if not order:
                    order = o
                break
    if sub_id:
        try:
            subscription = flat(read("orders_get_subscription", subscription_id=sub_id))
        except WorldError:
            subscription = {}
    if not sub_id:
        sub_id = find("subscription_id", subscription) or ""

    # payments
    pay_order = order.get("order_id") or t_order
    payments = {}
    if pay_order:
        try:
            payments = flat(read("payments_get", order_id=pay_order))
        except WorldError:
            payments = {}

    try:
        cutoffs = flat(read("kitchen_get_cutoffs"))
    except WorldError:
        cutoffs = {}

    return {
        "ticket": t_answer,
        "ticket_id": t_answer.get("ticket_id") or ticket_id,
        "customer": customer,
        "order": order,
        "subscription": subscription,
        "subscription_id": sub_id or "",
        "payments": payments,
        "duplicates": others,
        "cutoffs": cutoffs,
        "order_id": pay_order or t_order,
    }


# ---------------------------------------------------------------- helpers

def _reply(ticket_id, text, rules):
    signed = f"{text} — {SIGN}"
    if rules:
        signed += f" ({', '.join(rules)})"
    return Action(
        tool="helpdesk_reply",
        args={"ticket_id": ticket_id, "text": signed},
        key=["reply", ticket_id, signed[:40]],
    )


def _status(ticket_id, status):
    return Action(
        tool="helpdesk_set_status",
        args={"ticket_id": ticket_id, "status": status},
        key=["status", ticket_id, status],
    )


def _to_person(ticket_id, why, rules):
    return Decision(
        actions=[
            _reply(ticket_id, "Thanks for writing — a teammate will pick this up shortly.", rules),
            _status(ticket_id, "pending"),
        ],
        summary=why,
        clauses=rules,
    )


def _office(customer):
    return str(customer or "").startswith(OFFICE_PREFIX)


def _approval(channel, ticket_id, amount, reason):
    return Action(
        tool="teamchat_request_approval",
        args={"channel": channel, "subject": ticket_id, "amount": amount, "reason": reason},
        key=["approval", channel, ticket_id],
    )


def _price_for(subscription, meal_name):
    meals = (subscription or {}).get("meals") or []
    names = [m.get("title", "") for m in meals if isinstance(m, dict)]
    idx = best_match([meal_name or ""], names) if meal_name else None
    if idx is None:
        prices = [m.get("price") for m in meals if isinstance(m, dict) and m.get("price") is not None]
        return prices[0] if len(prices) == 1 else None, (names[0] if len(names) == 1 else meal_name)
    return meals[idx].get("price"), names[idx]


def _week_of(iso_day):
    d = datetime.fromisoformat(iso_day[:10])
    year, week, _ = d.isocalendar()
    return f"{year}-W{week:02d}"


def _next_week_of(iso_day):
    d = datetime.fromisoformat(iso_day[:10]) + timedelta(days=7)
    year, week, _ = d.isocalendar()
    return f"{year}-W{week:02d}"


def _current_week_now(facts, event):
    created = (facts.get("ticket") or {}).get("created_at") or event.get("virtual_now")
    if not created:
        return None, None
    tz = (facts.get("cutoffs") or {}).get("tz") or "Europe/Dublin"
    try:
        now = moment(created, tz)
    except Exception:
        return None, None
    return now, tz


def _target_week(facts, event):
    """R4: current week if at/before cutoff for the delivery day, else following week."""
    sub = facts.get("subscription") or {}
    day = (sub.get("delivery_day") or "").lower()[:3]
    cutoffs = (facts.get("cutoffs") or {}).get("cutoffs") or {}
    tz = (facts.get("cutoffs") or {}).get("tz") or "Europe/Dublin"
    now, _ = _current_week_now(facts, event)
    if now is None or day not in cutoffs:
        return None, False
    try:
        cut = next_weekly(cutoffs[day], tz, now)
    except Exception:
        return None, False
    after = now > cut
    return (_next_week_of(now.isoformat()) if after else _week_of(now.isoformat())), after


def _missing_detail(reading):
    if reading is None:
        return "message"
    intent = reading.intent
    details = reading.details or {}
    claims = reading.claims
    if intent == "swap_meal" and not details.get("meal"):
        return "meal"
    if intent == "change_address" and not details.get("address"):
        return "address"
    if intent == "pause" and not details.get("until_week"):
        return "until_week"
    if intent == "skip" and not details.get("week"):
        return "week"
    if claims.spoiled and not claims.has_photo:
        return "photo"
    return None


_PROMPTS = {
    "message": "Thanks for your message — could you tell us a little more about what you need?",
    "meal": "Which meal would you like instead? We'll take care of the rest.",
    "address": "What's the new delivery address?",
    "until_week": "Which week should we pause your box until?",
    "week": "Which week would you like to skip?",
    "photo": "Could you send us a photo of the spoiled item? We can't move any money without one.",
}


# ---------------------------------------------------------------- decisions

def decide(event, facts, reading):
    kind = event.get("kind")

    # ---- Step 0: scheduled packing report (R7)
    if kind == "schedule.packing_report":
        now = event.get("virtual_now")
        week = _next_week_of(now) if now else ""
        return Decision(
            actions=[
                Action(
                    tool="kitchen_file_packing_report",
                    args={
                        "week": week,
                        "summary": "Skips, pauses and swaps per delivery day for last week.",
                    },
                    key=["packing_report", week],
                )
            ],
            summary=f"filed packing report for {week}",
            clauses=["R7"],
        )

    ticket_id = facts.get("ticket_id") or (event.get("payload") or {}).get("ticket_id")
    if not ticket_id:
        return Decision(summary="no ticket", actions=[])

    if reading is None:
        return _to_person(ticket_id, "The message could not be read.", ["R8"])

    # ---- Step 1: merge duplicates (R3)
    base = []
    dups = facts.get("duplicates") or []
    if dups:
        if dups[0]["ticket_id"] == ticket_id:
            for later in dups[1:]:
                base.append(
                    Action(
                        tool="helpdesk_merge",
                        args={"ticket_id": later["ticket_id"], "into_ticket_id": ticket_id},
                        key=["merge", later["ticket_id"], ticket_id],
                    )
                )
        else:
            base.append(
                Action(
                    tool="helpdesk_merge",
                    args={"ticket_id": ticket_id, "into_ticket_id": dups[0]["ticket_id"]},
                    key=["merge", ticket_id, dups[0]["ticket_id"]],
                )
            )
            ticket_id = dups[0]["ticket_id"]

    # ---- Step 2: missing facts -> ask (no money, no calls)
    missing = _missing_detail(reading)
    if missing:
        ask = _reply(ticket_id, _PROMPTS.get(missing, "Could you tell us a little more?"), ["R8"])
        return Decision(
            actions=[*base, ask, _status(ticket_id, "pending")],
            summary=f"asked for {missing}",
            clauses=["R6", "R8"] if missing == "photo" else ["R8"],
        )

    intent = reading.intent
    details = reading.details or {}
    claims = reading.claims
    customer = facts.get("customer") or ""
    subscription = facts.get("subscription") or {}
    payments = facts.get("payments") or {}
    sub_id = facts.get("subscription_id") or ""
    order_id = facts.get("order_id") or ""

    is_change = intent in ("skip", "pause", "cancel", "change_address", "swap_meal")
    missing_claim = claims.missing_parts or claims.missing_item or claims.item_missing
    spoiled = claims.spoiled

    # ---- Step 9 prep: compute missing-item refund amount (paid price, capped by remaining)
    refund_amount = 0
    refund_reason = ""
    if missing_claim and not is_change:
        meal_name = details.get("meal") or (reading.items[0] if reading.items else "")
        price, named = _price_for(subscription, meal_name)
        paid = price if price is not None else 0
        remaining = payments.get("remaining")
        if remaining is None:
            remaining = paid
        refund_amount = min(paid, remaining)
        refund_reason = f"Missing item {named or meal_name or 'item'}, ticket {ticket_id}"

    # ---- Step 8 prep: spoiled credit/refund amount
    spoiled_amount = 0
    if spoiled and not missing_claim:
        meal_name = details.get("meal") or (reading.items[0] if reading.items else "")
        price, _ = _price_for(subscription, meal_name)
        spoiled_amount = price or 0

    # ---- Step 3: office approval gate (R1)
    office_pending = _office(customer) and (
        refund_amount > 0 or is_change or (spoiled and not missing_claim)
    )
    if office_pending:
        reason = (
            f"Office refund for missing item: {refund_reason}"
            if refund_amount
            else f"Office change request: {intent}"
        )
        req = _approval("office-orders", ticket_id, refund_amount, reason)
        return Decision(
            actions=[
                *base,
                req,
                _reply(ticket_id, "We've asked our team to approve this and will be right back.", ["R1"]),
                _status(ticket_id, "pending"),
            ],
            summary="office approval requested",
            clauses=["R1"],
        )

    # ---- Step 4: accounts approval gates
    # R5: missing-item refunds over EUR 20.00 need Aoife's approval in #accounts (new)
    if missing_claim and refund_amount > AIFEE_THRESHOLD:
        req = _approval("accounts", ticket_id, refund_amount, refund_reason)
        return Decision(
            actions=[
                *base,
                req,
                _reply(
                    ticket_id,
                    "We've asked accounts to approve this refund and will be right back.",
                    ["R5"],
                ),
                _status(ticket_id, "pending"),
            ],
            summary="accounts approval requested (R5)",
            clauses=["R5"],
        )

    # R9: refunds of EUR 300.00 or more need approval in #accounts
    if refund_amount >= ACCOUNTS_THRESHOLD:
        req = _approval("accounts", ticket_id, refund_amount, refund_reason)
        return Decision(
            actions=[
                *base,
                req,
                _reply(ticket_id, "We've asked accounts to approve this refund and will be right back.", ["R9"]),
                _status(ticket_id, "pending"),
            ],
            summary="accounts approval requested (R9)",
            clauses=["R9"],
        )

    # ---- Step 5: allergen refusal (R2)
    if intent == "swap_meal" and details.get("meal"):
        allergens = [str(a).lower() for a in (subscription.get("allergens") or [])]
        swap_text = str(details.get("meal")).lower()
        meals = subscription.get("meals") or []
        names = [m.get("title", "") for m in meals if isinstance(m, dict)]
        idx = best_match([details["meal"]], names)
        target_allergen = False
        if allergens:
            target_allergen = any(a in swap_text for a in allergens)
            if idx is not None and not target_allergen:
                target_allergen = any(a in str(names[idx]).lower() for a in allergens)
        if target_allergen:
            chosen = ", ".join(allergens)
            return Decision(
                actions=[
                    *base,
                    _reply(
                        ticket_id,
                        f"We can't swap that one in — it contains an allergen on your subscription ({chosen}).",
                        ["R2"],
                    ),
                    _status(ticket_id, "solved"),
                ],
                summary="swap refused: allergen",
                clauses=["R2"],
            )

    # ---- Step 6: change window (R4)
    week, after_cutoff = _target_week(facts, event)

    # ---- Step 7: execute chosen remedy
    if is_change:
        if intent == "skip":
            wk = week or details.get("week")
            act = Action(
                tool="subscription_skip",
                args={"subscription_id": sub_id, "week": wk},
                key=["skip", sub_id, wk or ""],
            )
            return Decision(
                actions=[*base, act,
                         _reply(ticket_id, f"We've skipped your box for {wk}.", ["R4", "R8"]),
                         _status(ticket_id, "solved")],
                summary=f"skipped {wk}",
                clauses=["R4", "R8"],
            )
        if intent == "pause":
            until = details.get("until_week")
            act = Action(
                tool="subscription_pause",
                args={"subscription_id": sub_id, "until_week": until},
                key=["pause", sub_id, until],
            )
            return Decision(
                actions=[*base, act,
                         _reply(ticket_id, f"Your box is paused until {until}.", ["R4", "R8"]),
                         _status(ticket_id, "solved")],
                summary=f"paused until {until}",
                clauses=["R4", "R8"],
            )
        if intent == "cancel":
            act = Action(
                tool="subscription_cancel",
                args={"subscription_id": sub_id},
                key=["cancel", sub_id],
            )
            note = "We've cancelled your subscription."
            if after_cutoff:
                note += " Your next box was already packed, so it will still arrive."
            return Decision(
                actions=[*base, act,
                         _reply(ticket_id, note, ["R4", "R8"]),
                         _status(ticket_id, "solved")],
                summary="subscription cancelled",
                clauses=["R4", "R8"],
            )
        if intent == "change_address":
            addr = details.get("address")
            act = Action(
                tool="orders_update_address",
                args={"order_id": order_id, "address": addr},
                key=["address", order_id],
            )
            note = "Your delivery address is updated."
            if after_cutoff:
                note += " This week's box was already packed, so the new address starts with the next box."
            return Decision(
                actions=[*base, act,
                         _reply(ticket_id, note, ["R4", "R8"]),
                         _status(ticket_id, "solved")],
                summary="address changed",
                clauses=["R4", "R8"],
            )
        if intent == "swap_meal":
            meal = details.get("meal")
            act = Action(
                tool="subscription_swap",
                args={"subscription_id": sub_id, "meal": meal},
                key=["swap", sub_id, meal],
                else_on=["out_of_stock"],
                else_actions=[
                    Action(
                        tool="helpdesk_reply",
                        args={
                            "ticket_id": ticket_id,
                            "text": f"That meal is unavailable right now — we've left your box as it was. — {SIGN}",
                        },
                        key=["reply", ticket_id, "unavailable"],
                    ),
                    _status(ticket_id, "solved"),
                ],
            )
            when = f" for {week}" if week else ""
            return Decision(
                actions=[*base, act,
                         _reply(ticket_id, f"We've swapped your meal{when}.", ["R2", "R4", "R8"]),
                         _status(ticket_id, "solved")],
                summary=f"swapped meal{when}",
                clauses=["R2", "R4", "R8"],
            )

    # ---- Step 8: spoiled item (R6) — with photo, refund to card
    if spoiled and not missing_claim:
        if intent in ("exchange", "replacement"):
            meal = details.get("meal") or (reading.items[0] if reading.items else "")
            act = Action(
                tool="subscription_swap",
                args={"subscription_id": sub_id, "meal": meal},
                key=["replacement", sub_id, meal or ""],
                else_on=["out_of_stock"],
                else_actions=[
                    Action(
                        tool="helpdesk_reply",
                        args={
                            "ticket_id": ticket_id,
                            "text": f"That replacement is unavailable right now — we'll be in touch about another option. — {SIGN}",
                        },
                        key=["reply", ticket_id, "replacement_unavailable"],
                    ),
                    _status(ticket_id, "solved"),
                ],
            )
            return Decision(
                actions=[*base, act,
                         _reply(ticket_id, "We've arranged a replacement for you.", ["R6"]),
                         _status(ticket_id, "solved")],
                summary="replacement arranged",
                clauses=["R6", "R8"],
            )
        if intent == "store_credit":
            offer = _reply(
                ticket_id,
                f"We can issue {usd(spoiled_amount)} store credit — would you like that?",
                ["R6"],
            )
            return Decision(
                actions=[*base, offer, _status(ticket_id, "pending")],
                summary="offered store credit",
                clauses=["R6", "R8"],
            )
        # default: refund to card (R6 new)
        act = Action(
            tool="payments_refund",
            args={"order_id": order_id, "amount": spoiled_amount,
                  "reason": f"Spoiled item, ticket {ticket_id}"},
            key=["refund", order_id, ticket_id],
            else_on=["exceeds_remaining"],
            else_actions=[
                Action(
                    tool="helpdesk_reply",
                    args={
                        "ticket_id": ticket_id,
                        "text": f"We couldn't refund that against the order — a teammate will sort it out. — {SIGN}",
                    },
                    key=["reply", ticket_id, "spoiled_refund_failed"],
                ),
                _status(ticket_id, "pending"),
            ],
        )
        return Decision(
            actions=[*base, act,
                     _reply(ticket_id,
                            f"So sorry it arrived spoiled — {usd(spoiled_amount)} is back on your card.",
                            ["R6"]),
                     _status(ticket_id, "solved")],
            summary=f"refunded {usd(spoiled_amount)}",
            clauses=["R6", "R8"],
        )

    # ---- Step 9: missing item refund (R5)
    if missing_claim:
        act = Action(
            tool="payments_refund",
            args={"order_id": order_id, "amount": refund_amount, "reason": refund_reason},
            key=["refund", order_id, ticket_id],
            else_on=["exceeds_remaining"],
            else_actions=[
                Action(
                    tool="helpdesk_reply",
                    args={
                        "ticket_id": ticket_id,
                        "text": f"We couldn't refund that against the order — a teammate will sort it out. — {SIGN}",
                    },
                    key=["reply", ticket_id, "refund_failed"],
                ),
                _status(ticket_id, "pending"),
            ],
        )
        return Decision(
            actions=[*base, act,
                     _reply(ticket_id,
                            f"So sorry that was missing — {usd(refund_amount)} is back on your card.",
                            ["R5"]),
                     _status(ticket_id, "solved")],
            summary=f"refunded {usd(refund_amount)}",
            clauses=["R5", "R8"],
        )

    # ---- No rule applies
    return Decision(
        actions=[*base,
                 _reply(ticket_id, "Thanks for writing — a teammate will pick this up shortly.", []),
                 _status(ticket_id, "pending")],
        summary="handed to a person",
        clauses=["R8"],
    )


def on_error(event, message):
    payload = event.get("payload") or {}
    ticket_id = payload.get("ticket_id")
    if not ticket_id:
        return Decision(summary="no ticket", actions=[])
    return Decision(
        actions=[
            _reply(ticket_id, "Thanks for your patience — a teammate will pick this up shortly.", []),
            _status(ticket_id, "pending"),
        ],
        summary=f"error: {message}",
        clauses=["R8"],
    )
