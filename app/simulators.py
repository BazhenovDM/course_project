from datetime import timedelta

from app.http import ApiError


DEPARTED = "Рейс уже отправился"
DECLINED = "Отказ поставщика"


def supplier_reply(connection, operation_id, outcome, reason):
    context = connection.execute(
        "SELECT * FROM supplier_simulation_context(%s)", (operation_id,)
    ).fetchone()
    if reason is not None and outcome != "declined":
        raise ApiError("INVALID_FIELDS", {"reason": "Причина указывается для отказа"})

    recorded = {}
    if outcome == "confirmed" and context["state"] in {"confirmed", "declined"}:
        recorded = connection.execute(
            "SELECT confirmation_ref, decline_reason FROM supplier_operations WHERE id = %s", (operation_id,),
        ).fetchone()

    if context["kind"] == "issue":
        ticket = (recorded.get("confirmation_ref") or f"000{operation_id:010d}") if outcome == "confirmed" else None
        return connection.execute(
            "SELECT apply_issue_result(%s, %s, %s, %s) AS result",
            (operation_id, outcome, ticket, reason or (DECLINED if outcome == "declined" else None)),
        ).fetchone()["result"]

    reference = expiration = None
    if outcome == "confirmed":
        turn_into_decline = context["state"] in {"pending", "unknown"} and context["departure_at"] <= context["as_of"]
        if turn_into_decline or recorded.get("decline_reason") == DEPARTED:
            outcome = "declined"
            reason = DEPARTED
        else:
            reference = recorded.get("confirmation_ref") or f"H-{operation_id}"
            expiration = context["expires_at"] or min(
                context["as_of"] + timedelta(minutes=15), context["departure_at"]
            )
    return connection.execute(
        "SELECT apply_hold_result(%s, %s, %s, %s, %s) AS result",
        (operation_id, outcome, reference, expiration, reason or (DECLINED if outcome == "declined" else None)),
    ).fetchone()["result"]


def payment_reply(connection, attempt_id, outcome):
    payment = connection.execute(
        "SELECT provider_payment_id, amount, currency FROM payment_attempts WHERE id = %s",
        (attempt_id,),
    ).fetchone()
    if payment is None:
        raise ApiError("NOT_FOUND")
    return connection.execute(
        "SELECT apply_payment_result(%s, %s, %s, %s, %s) AS result",
        (attempt_id, outcome, payment["provider_payment_id"], payment["amount"], payment["currency"]),
    ).fetchone()["result"]
