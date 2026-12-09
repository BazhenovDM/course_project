import argparse
import os
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx


def demonstrate(base_url):
    with httpx.Client(base_url=base_url, timeout=10) as client:
        def request(method, path, *, role=None, expected=200, **options):
            headers = {"Authorization": f"Bearer {os.environ[f'AIR_{role}_TOKEN']}"} if role else {}
            response = client.request(method, path, headers=headers, **options)
            if response.status_code != expected:
                raise RuntimeError(f"{method} {path}: ожидался HTTP {expected}, получено {response.status_code}: {response.text}")
            return response.json()

        customer, employee = "CUSTOMER1", "STAFF"
        request("GET", "/health")
        flight = request("GET", "/staff/flights", role=employee, params={"q": "DEMO101"})["items"][0]
        departure_day = datetime.fromisoformat(flight["departure_at"]).astimezone(ZoneInfo("Europe/Moscow")).date()
        fare = request("POST", "/staff/offers", role=employee, expected=201, json={
            "flight_id": flight["id"], "fare_code": "DEMO-" + uuid4().hex[:8],
            "price": "4600.00", "fare_terms": "Ручная кладь",
        })
        offers = request("GET", "/offers", params={
            "origin": "SVO", "destination": "KZN", "departure_date": departure_day, "sort": "price",
        })["items"]
        if not any(item["offer_id"] == fare["id"] for item in offers):
            raise RuntimeError("Новый будущий тариф отсутствует в результатах поиска")
        passenger = request("GET", "/passengers", role=customer)["items"][0]
        changed = request("PATCH", f"/staff/offers/{fare['id']}", role=employee, json={"price": "4800.00"})
        body = {"offer_id": fare["id"], "offer_version": fare["version"], "passenger_id": passenger["id"]}
        conflict = request("POST", "/orders", role=customer, expected=409, json=body)
        if conflict["code"] != "OFFER_CHANGED":
            raise RuntimeError(f"Ожидался конфликт версии, получено {conflict}")

        def place_order():
            created = request("POST", "/orders", role=customer, expected=201,
                              json={**body, "offer_version": changed["version"]})
            request("POST", f"/staff/simulate/supplier-operations/{created['operation_id']}/result",
                    role=employee, json={"outcome": "confirmed"})
            return created["order_id"]

        purchases = []
        for reconcile in (False, True):
            order_id = place_order()
            endpoint = f"/orders/{order_id}"
            if not reconcile:
                rejected = request("POST", endpoint + "/payment-attempts", role=customer,
                                   json={"request_key": str(uuid4())})
                declined = request("POST", f"/staff/simulate/payment-attempts/{rejected['payment_attempt_id']}/result",
                                   role=employee, json={"outcome": "declined"})
                if declined["state"] != "declined" or declined["order_state"] != "ready_to_pay":
                    raise RuntimeError("После отказа заказ не вернулся к ожиданию оплаты")
            payment = request("POST", endpoint + "/payment-attempts", role=customer,
                              json={"request_key": str(uuid4())})
            request("POST", f"/staff/simulate/payment-attempts/{payment['payment_attempt_id']}/result",
                    role=employee, json={"outcome": "confirmed"})
            issue = request("POST", endpoint + "/issue", role=customer)
            supplier_path = f"/staff/simulate/supplier-operations/{issue['operation_id']}/result"
            case_id = None
            if reconcile:
                unknown = request("POST", supplier_path, role=employee, json={"outcome": "unknown"})
                case_id = unknown["support_case_id"]
                repeated = request("POST", endpoint + "/issue", role=customer)
                if repeated["operation_id"] != issue["operation_id"]:
                    raise RuntimeError("Повтор выпуска зарегистрировал новую операцию")
            ticket = request("POST", supplier_path, role=employee, json={"outcome": "confirmed"})
            detail = request("GET", endpoint, role=customer)
            if detail["ticket_number"] != ticket["ticket_number"] or detail["price"] != "4800.00":
                raise RuntimeError("Карточка заказа расходится с результатом выпуска и снимком тарифа")
            if case_id is not None:
                case = request("GET", f"/staff/support-cases/{case_id}", role=employee)
                if case["state"] != "resolved":
                    raise RuntimeError("Позднее подтверждение не закрыло обращение")
            purchases.append((order_id, ticket["ticket_number"], case_id))

    return purchases


def main():
    parser = argparse.ArgumentParser(description="Сквозной прогон S1–S3 через работающий HTTP API")
    parser.add_argument("--url", default="http://localhost:58000")
    args = parser.parse_args()
    for order_id, ticket, case_id in demonstrate(args.url):
        print(f"Заказ {order_id}: билет {ticket}, закрытое обращение {case_id or '—'}")


if __name__ == "__main__":
    main()
