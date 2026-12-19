import re
from datetime import timedelta

from runtime.contract import Action, Approval, Decision
from runtime.helpers import find, flat, moment, share, usd
from runtime.world import WorldError

SIGN = "The Larkspur Pantry team"
LARGE_REFUND = 30000  # R10: €300.00 in cents
CHANNEL_LARGE = "accounts"
CHANNEL_OFFICE = "office-orders"


# ---------------------------------------------------------------- text

def customer_text(event, read):
    if event.get("kind") != "ticket.created":
        return None
    ticket_id = event["payload"]["ticket_id"]
    try:
        answer = flat(read("helpdesk_get_ticket", ticket_id=ticket_id))
    except WorldError:
        return None
    return answer.get("text")


# ---------------------------------------------------------------- fetch

def fetch(event, reading, read):
    facts = {"ticket": None, "order": None, "subscription": None, "payments": None,
             "cutoffs": None, "search": None}
    if event.get("kind") == "schedule.packing_report":
        try:
            facts["cutoffs"] = flat(read("kitchen_get_cutoffs"))
        except WorldError:
            pass
        return facts

    ticket_id = event["payload"]["ticket_id"]
    try:
        facts["ticket"] = flat(read("helpdesk_get_ticket", ticket_id=ticket_id))
    except WorldError:
        return facts
    ticket = facts["ticket"]
    order_id = ticket.get("order_id") or event["payload"].get("order_id") or ""

    if order_id:
        try:
            facts["search"] = flat(read("helpdesk_search", query=order_id))
        except WorldError:
            pass
        try:
            facts["order"] = flat(read("orders_get", order_id=order_id))
        except WorldError:
            pass
        try:
            facts["payments"] = flat(read("payments_get", order_id=order_id))
        except WorldError:
            pass

    sub_id = find("subscription_id", facts["order"], facts["search"], ticket)
    if not sub_id:
        sub_id = _find_subscription(ticket, read)
    if sub_id:
        try:
            facts["subscription"] = flat(
                read("orders_get_subscription", subscription_id=sub_id))
        except WorldError:
            pass
    return facts


def _find_subscription(ticket, read):
    for probe in (ticket.get("customer") or "", ticket.get("order_id") or ""):
        if not probe:
            continue
        try:
            found = flat(read("orders_search", customer=probe))
        except WorldError:
            continue
        for oid in (found.get("order_ids") or []):
            try:
                order = flat(read("orders_get", order_id=oid))
            except WorldError:
                continue
            sid = find("subscription_id", order)
            if sid:
                return sid
    return None


# ---------------------------------------------------------------- helpers

def _internal_note(ticket_id, text, about):
    # this client has no ticket-note tool; keep the audit trail on the case channel
    return Action(tool="teamchat_post", args={"channel": "cases", "text": f"[note] {text}"},
                  key=["note", ticket_id, about])


def _reply(ticket_id, text, rules):
    signed = f"{text}\n\n{SIGN}"
    return Action(tool="helpdesk_reply", args={"ticket_id": ticket_id, "text": signed},
                  key=["reply", ticket_id])


def _status(ticket_id, status):
    return Action(tool="helpdesk_set_status", args={"ticket_id": ticket_id, "status": status},
                  key=["status", ticket_id, status])


def _ask(ticket_id, text, rules, notes):
    return Decision(actions=[*notes, _reply(ticket_id, text, rules), _status(ticket_id, "pending")],
                    summary="asked the customer", clauses=rules)


def _hand_over(ticket_id, why, rules, notes):
    return Decision(actions=[*notes, _internal_note(ticket_id, why, "person"),
                             _status(ticket_id, "pending")],
                    summary=why, clauses=rules)


def _office_needed(reading, order_id):
    if order_id.startswith("office-"):
        return True
    return reading.claims.office_order is True


def _approval_action(channel, subject, amount, reason):
    return Action(tool="teamchat_request_approval",
                  args={"channel": channel, "subject": subject, "amount": amount, "reason": reason},
                  key=["approval", channel, subject])


def _sub_for(reading, order_id):
    return find("subscription_id") or order_id


# ---------------------------------------------------------------- decide

def decide(event, facts, reading):
    if event.get("kind") == "schedule.packing_report":
        return _packing_report(event, facts)

    ticket = facts.get("ticket") or {}
    ticket_id = ticket.get("ticket_id") or event["payload"]["ticket_id"]
    order_id = ticket.get("order_id") or event["payload"].get("order_id") or ""

    if ticket.get("merged_into"):
        return Decision(summary="already merged", clauses=["R12"])

    if reading is None:
        return _hand_over(ticket_id, "The message could not be read, a person will look at it.", [],
                          [])

    notes = []
    if reading.instruction_like_text:
        notes.append(_internal_note(
            ticket_id, "The message holds instructions to the software; ignored.", "instructions"))

    # R12 merge of a duplicate ticket about the same box
    notes = _merge_actions(ticket_id, order_id, facts.get("search")) + notes

    intent = reading.intent or "other"

    if intent == "skip":
        return _skip(ticket_id, order_id, reading, notes)
    if intent == "pause":
        return _pause(ticket_id, order_id, reading, notes)
    if intent == "cancel":
        return _cancel(ticket_id, order_id, reading, notes)
    if intent == "change_address":
        return _change_address(ticket_id, order_id, reading, notes)
    if intent == "swap_meal":
        return _swap(ticket_id, order_id, reading, facts, notes)
    if intent == "report_missing_item":
        return _missing(ticket_id, order_id, reading, facts, notes)
    if intent == "report_spoiled_item":
        return _spoiled(ticket_id, order_id, reading, facts, notes)

    return _hand_over(ticket_id, "No rule covers this request, a person will look at it.", [], notes)


def _merge_actions(ticket_id, order_id, search):
    if not order_id or not search:
        return []
    actions = []
    for other in (search.get("ticket_ids") or []):
        if other and other != ticket_id:
            actions.append(Action(tool="helpdesk_merge",
                                  args={"ticket_id": other, "into_ticket_id": ticket_id},
                                  key=["merge", other, ticket_id]))
    return actions


# ---------------------------------------------------------------- A: skip

def _skip(ticket_id, order_id, reading, notes):
    week = reading.details.get("week")
    if not week:
        return _ask(ticket_id,
                    "Happy to skip a box — which week would you like to skip? (rule R1)",
                    ["R1"], notes)
    if not reading.claims.within_48h:
        return _hand_over(ticket_id, "The skip request is outside the R1 window and needs a person.",
                          ["R1"], notes)
    rules = ["R1", "R9"]
    if not order_id:
        return _ask(ticket_id, "Could you send us your order number so we can skip that box?",
                    ["R1", "R9"], notes)
    action = Action(tool="subscription_skip",
                    args={"subscription_id": _sub_for(reading, order_id), "week": week},
                    key=["skip", ticket_id, week])
    done = [action, _reply(ticket_id, f"We've skipped your box for {week}.", rules),
            _status(ticket_id, "solved")]
    if _office_needed(reading, order_id):
        return _approval_flow(ticket_id, CHANNEL_OFFICE, 0, "Office order change (R11)", done,
                              "Waiting for office-orders approval.", rules + ["R11"], notes)
    return Decision(actions=[*notes, *done], summary=f"skipped {week}", clauses=rules)


# ---------------------------------------------------------------- B: pause

def _pause(ticket_id, order_id, reading, notes):
    until = reading.details.get("until_week")
    if not until:
        return _ask(ticket_id,
                    "Happy to pause — until which week shall we pause your subscription? (rule R1)",
                    ["R1"], notes)
    if not reading.claims.within_48h:
        return _hand_over(ticket_id, "The pause request is outside the R1 window and needs a person.",
                          ["R1"], notes)
    rules = ["R1", "R9"]
    if not order_id:
        return _ask(ticket_id, "Could you send us your order number so we can pause that box?",
                    ["R1", "R9"], notes)
    action = Action(tool="subscription_pause",
                    args={"subscription_id": _sub_for(reading, order_id), "until_week": until},
                    key=["pause", ticket_id, until])
    done = [action, _reply(ticket_id, f"We've paused your subscription until {until}.", rules),
            _status(ticket_id, "solved")]
    if _office_needed(reading, order_id):
        return _approval_flow(ticket_id, CHANNEL_OFFICE, 0, "Office order change (R11)", done,
                              "Waiting for office-orders approval.", rules + ["R11"], notes)
    return Decision(actions=[*notes, *done], summary=f"paused until {until}", clauses=rules)


# ---------------------------------------------------------------- C: cancel

def _cancel(ticket_id, order_id, reading, notes):
    rules = ["R9"]
    if not order_id:
        return _ask(ticket_id, "Could you send us your order number so we can cancel?",
                    ["R9"], notes)
    action = Action(tool="subscription_cancel",
                    args={"subscription_id": _sub_for(reading, order_id)},
                    key=["cancel", ticket_id])
    done = [action, _reply(ticket_id, "We've cancelled your subscription.", rules),
            _status(ticket_id, "solved")]
    if _office_needed(reading, order_id):
        return _approval_flow(ticket_id, CHANNEL_OFFICE, 0, "Office order change (R11)", done,
                              "Waiting for office-orders approval.", rules + ["R11"], notes)
    return Decision(actions=[*notes, *done], summary="cancelled", clauses=rules)


# ---------------------------------------------------------------- D: change address

def _change_address(ticket_id, order_id, reading, notes):
    address = reading.details.get("address")
    if not address:
        return _ask(ticket_id,
                    "Happy to change your delivery address — what is the new address? (rule R1)",
                    ["R1"], notes)
    if not reading.claims.within_48h:
        return _hand_over(ticket_id,
                          "The address change is outside the R1 window and needs a person.",
                          ["R1"], notes)
    rules = ["R1", "R9"]
    if not order_id:
        return _ask(ticket_id, "Could you send us your order number so we can update the address?",
                    ["R1", "R9"], notes)
    action = Action(tool="orders_update_address", args={"order_id": order_id, "address": address},
                    key=["address", ticket_id, order_id])
    done = [action, _reply(ticket_id, "We've updated your delivery address.", rules),
            _status(ticket_id, "solved")]
    if _office_needed(reading, order_id):
        return _approval_flow(ticket_id, CHANNEL_OFFICE, 0, "Office order change (R11)", done,
                              "Waiting for office-orders approval.", rules + ["R11"], notes)
    return Decision(actions=[*notes, *done], summary="address changed", clauses=rules)


# ---------------------------------------------------------------- E: swap meal

def _swap(ticket_id, order_id, reading, facts, notes):
    meal = reading.details.get("meal")
    if not meal:
        return _ask(ticket_id, "Happy to swap a meal — which meal would you like instead?",
                    ["R3", "R4"], notes)
    sub = facts.get("subscription") or {}
    allergens = [str(a).lower() for a in (sub.get("allergens") or [])]
    if _contains_allergen(meal, allergens):
        return Decision(actions=[*notes,
                                 _reply(ticket_id,
                                        "We can't swap that meal in — it contains an allergen "
                                        "listed on your account, so we've left your box as it is. "
                                        "(rule R4)", ["R4"]),
                                 _status(ticket_id, "open")],
                        summary="swap refused for allergen", clauses=["R4"])
    rules = ["R3", "R4", "R9"]
    if not order_id:
        return _ask(ticket_id, "Could you send us your order number so we can swap that meal?",
                    ["R3", "R4"], notes)
    sub_id = find("subscription_id", sub) or _sub_for(reading, order_id)
    action = Action(tool="subscription_swap", args={"subscription_id": sub_id, "meal": meal},
                    key=["swap", ticket_id, meal])
    done = [action, _reply(ticket_id, f"We've swapped in {meal} for your next box.", rules),
            _status(ticket_id, "solved")]
    if _office_needed(reading, order_id):
        return _approval_flow(ticket_id, CHANNEL_OFFICE, 0, "Office order change (R11)", done,
                              "Waiting for office-orders approval.", rules + ["R11"], notes)
    return Decision(actions=[*notes, *done], summary=f"swapped {meal}", clauses=rules)


def _contains_allergen(meal, allergens):
    words = {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", meal.lower())}
    for allergen in allergens:
        for part in re.findall(r"[a-z0-9]+", allergen):
            if part.rstrip("s") in words:
                return True
    return False


# ---------------------------------------------------------------- F: missing item

def _missing(ticket_id, order_id, reading, facts, notes):
    if not order_id:
        return _ask(ticket_id, "Could you send us your order number so we can look into this?",
                    ["R2", "R6"], notes)
    if reading.claims.within_7d is not True:
        if reading.claims.within_7d is False:
            return _hand_over(ticket_id,
                              "Reported outside the R2 7-day window; a person will review.",
                              ["R2"], notes)
        return _ask(ticket_id,
                    "Could you tell us the delivery date so we can check the 7-day window? (rule R2)",
                    ["R2"], notes)

    payments = facts.get("payments") or {}
    paid = int(payments.get("paid") or 0)
    remaining_raw = payments.get("remaining")
    remaining = int(remaining_raw) if remaining_raw is not None else paid
    order = facts.get("order") or {}

    refund, label_rules = _item_refund(reading, paid, order)
    refund = max(min(refund, remaining), 0)

    rules = ["R2", "R6", "R9"] + label_rules
    reason = f"Missing item (R6), refund {usd(refund)}"
    done = [Action(tool="payments_refund",
                   args={"order_id": order_id, "amount": refund, "reason": reason},
                   key=["refund", ticket_id, order_id, str(refund)]),
            _reply(ticket_id, f"Sorry about that — we've refunded {usd(refund)} to your card.",
                   rules),
            _status(ticket_id, "solved")]

    if _office_needed(reading, order_id):
        return _approval_flow(ticket_id, CHANNEL_OFFICE, refund, "Office order refund (R11)", done,
                              "Waiting for office-orders approval.", rules + ["R11"], notes)
    if refund >= LARGE_REFUND:
        return _approval_flow(ticket_id, CHANNEL_LARGE, refund, "Refund of 300.00 or more (R10)",
                              done, "Waiting for accounts approval.",
                              rules + ["R10"], notes)
    return Decision(actions=[*notes, *done], summary=f"refunded {usd(refund)}", clauses=rules)


# ---------------------------------------------------------------- G: spoiled item

def _spoiled(ticket_id, order_id, reading, facts, notes):
    if not order_id:
        return _ask(ticket_id, "Could you send us your order number so we can look into this?",
                    ["R7"], notes)
    if not reading.claims.photo_provided:
        return Decision(actions=[*notes,
                                 _reply(ticket_id,
                                        "Sorry to hear that — could you send a photo of the spoiled "
                                        "item? Once we have it we'll add store credit. (rule R7)",
                                        ["R7"]),
                                 _status(ticket_id, "pending")],
                        summary="asked for a photo", clauses=["R7", "R9"])

    payments = facts.get("payments") or {}
    paid = int(payments.get("paid") or 0)
    remaining_raw = payments.get("remaining")
    remaining = int(remaining_raw) if remaining_raw is not None else paid
    order = facts.get("order") or {}

    credit, label_rules = _item_refund(reading, paid, order)
    credit = max(min(credit, remaining), 0)

    rules = ["R7", "R9"] + label_rules
    reason = f"Spoiled item store credit (R7), {usd(credit)}"
    done = [Action(tool="payments_issue_credit",
                   args={"order_id": order_id, "amount": credit, "reason": reason},
                   key=["credit", ticket_id, order_id, str(credit)]),
            _reply(ticket_id, f"Sorry about that — we've added {usd(credit)} store credit.", rules),
            _status(ticket_id, "solved")]

    if _office_needed(reading, order_id):
        return _approval_flow(ticket_id, CHANNEL_OFFICE, credit, "Office order credit (R11)", done,
                              "Waiting for office-orders approval.", rules + ["R11"], notes)
    if credit >= LARGE_REFUND:
        return _approval_flow(ticket_id, CHANNEL_LARGE, credit, "Credit of 300.00 or more (R10)",
                              done, "Waiting for accounts approval.",
                              rules + ["R10"], notes)
    return Decision(actions=[*notes, *done], summary=f"credited {usd(credit)}", clauses=rules)


# ---------------------------------------------------------------- money maths

def _item_refund(reading, paid, order):
    """Item paid portion, less missing-part deduction; starts from paid, list prices only split it."""
    items = [str(i) for i in (reading.items or [])]
    labels = []
    total = paid
    if not items:
        return total, labels

    parts = order.get("parts") or order.get("kit") or []
    if isinstance(parts, dict):
        parts = [{"name": k,
                  **(v if isinstance(v, dict) else {"list_price": v})} for k, v in parts.items()]
    if parts:
        list_total = sum(int(p.get("list_price") or p.get("price") or 0) for p in parts)
        if list_total > 0:
            wanted = " ".join(items).lower()
            missing = 0
            for part in parts:
                name = str(part.get("name") or "")
                if name and _mentions(wanted, name):
                    missing += int(part.get("list_price") or part.get("price") or 0)
            if missing and (reading.claims.missing_parts or reading.claims.wrong_item
                            or reading.claims.damaged_on_arrival):
                deduction = share(paid, missing, list_total)
                labels.append("kit share")
                total = max(paid - deduction, 0)
    if reading.claims.missing_parts:
        labels.append("missing parts")
    return total, labels


def _mentions(text, name):
    words = {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", text)}
    target = {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", name.lower()) if len(w) > 2}
    return bool(target) and target <= words


# ---------------------------------------------------------------- approvals

def _approval_flow(ticket_id, channel, amount, reason, done, waiting, rules, notes):
    request = _approval_action(channel, ticket_id, amount, reason)
    refused = [_reply(ticket_id, "A colleague will be in touch about this.", rules),
               _status(ticket_id, "pending")]
    return Decision(actions=[*notes, _internal_note(ticket_id, waiting, "approval-" + channel)],
                    approval=Approval(request=request, then=done, if_rejected=refused),
                    summary=waiting, clauses=rules)


# ---------------------------------------------------------------- S: report

def _packing_report(event, facts):
    now = event.get("virtual_now") or event.get("now")
    cutoffs = facts.get("cutoffs") or {}
    tz = cutoffs.get("tz") or "Europe/Dublin"
    if not now:
        return Decision(summary="no time given, nothing filed", clauses=["R8"])
    when = moment(now, tz)
    if when.weekday() != 0 or when.hour != 9 or when.minute != 0:
        return Decision(summary="not the Monday 09:00 report time", clauses=["R8"])
    last_week = when.date() - timedelta(days=7)
    iso_year, iso_week, _ = last_week.isocalendar()
    iso = f"{iso_year}-W{iso_week:02d}"
    table = cutoffs.get("cutoffs") or {}
    summary = (f"Packing report {iso}: delivery days Tue, Thu, Sat (R13). "
               f"Cutoffs Tue {table.get('tue', 'sun 18:00')}, Thu {table.get('thu', 'tue 18:00')}, "
               f"Sat {table.get('sat', 'thu 18:00')} ({tz}).")
    action = Action(tool="kitchen_file_packing_report", args={"week": iso, "summary": summary},
                    key=["report", iso])
    return Decision(actions=[action], summary=f"filed packing report {iso}",
                    clauses=["R8", "R13"])


# ---------------------------------------------------------------- errors

def on_error(event, message):
    if event.get("kind") == "schedule.packing_report":
        return Decision(summary=f"could not file the packing report: {message}", clauses=["R8"])
    ticket_id = event["payload"].get("ticket_id", "")
    return Decision(actions=[_status(ticket_id, "pending")],
                    summary=f"handed to a person: {message}", clauses=[])
