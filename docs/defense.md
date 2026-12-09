# Сценарий защиты

## Запуск и данные

Выполните запуск и наполнение из [README](../README.md). Проверьте `GET /health`, откройте Swagger. В Swagger используйте кнопку **Authorize**, чтобы переключать покупателя и сотрудника. Заказы и карточки можно воспроизвести на чистом проекте Compose. Для сквозного прогона используйте `scripts.demo`.

## Покупка через Swagger

1. **S1. Тариф и удержание.** Найдите будущий московский вылет `DEMO101` через `GET /staff/flights?q=DEMO101`. Укажите его местную дату в `GET /offers` вместе с `origin=SVO` и `destination=KZN`. Возьмите `offer_id` и `offer_version`. От имени покупателя получите `passenger_id` через `GET /passengers`. Поменяйте цену через `PATCH /staff/offers/{id}` и отправьте старую версию в `POST /orders`. Ответ `OFFER_CHANGED` содержит текущую версию и цену. Повторите с новой версией. По `operation_id` отправьте `{"outcome":"confirmed"}` в `POST /staff/simulate/supplier-operations/{id}/result`.
2. **S2. Оплата и выпуск.** В `POST /orders/{id}/payment-attempts` передайте UUID `request_key`. Для учебного отказа сначала подайте `declined` в `POST /staff/simulate/payment-attempts/{attempt_id}/result`, затем начните новую попытку с новым UUID. Подтвердите её. Зарегистрируйте выпуск через `POST /orders/{id}/issue` и подтвердите исходный запрос выпуска через имитатор поставщика. Карточка `GET /orders/{id}` показывает удержание, попытки, историю, номер билета и принятую цену.
3. **S3. Потерянный ответ.** Оформите новый заказ, подтвердите удержание и оплату, зарегистрируйте выпуск. Подайте `unknown` по этому выпуску. Покупатель увидит подтверждённую оплату и обращение. Сотрудник откроет карточку `GET /staff/support-cases/{id}`. Повторите регистрацию выпуска и сравните идентификатор. Подайте `confirmed` по тому же запросу, проверьте `ticketed` и закрытие обращения. Для демонстрации ответа после истечения срока можно дождаться окончания удержания или запустить тест A6 на выделенной БД с управляемым временем удержания.
4. **CRUD.** Создайте и удалите неиспользуемый аэропорт или тариф. Попробуйте удалить рейс использованного тарифа. API вернёт `ENTITY_IN_USE`. Изменение цены использованного тарифа обновляет каталог, а заказ сохраняет снимок.

## SQL, транзакции и права

Для ручной проверки откройте `psql` внутри контейнера PostgreSQL. Имя базы соответствует файлу окружения.

```bash
docker compose --env-file .env.example exec db psql -U postgres -d airfare
```

```sql
SET search_path = air, pg_catalog;
SELECT order_id, stored_state, state, price, hold_number, is_paid, ticket_number
FROM v_order_summary ORDER BY order_id DESC LIMIT 10;

SELECT id, order_id, reason, source_type, source_state
FROM v_open_support_cases ORDER BY opened_at, id LIMIT 10;

SELECT entity, operation, occurred_at, previous_values->>'state', new_values->>'state'
FROM audit_log ORDER BY id DESC LIMIT 12;

SET ROLE air_app;
SELECT * FROM mv_daily_payments ORDER BY payment_day DESC LIMIT 7;
UPDATE tickets SET ticket_number = 'FORBIDDEN' WHERE false;
RESET ROLE;
```

Для воспроизводимого подтверждения отката используйте проверки A7. Первая мешает завершающей записи события T1. Вторая подаёт номер уже существующего билета в T2. Тест сравнивает состояние до и после с отдельного соединения. Для C1 выведите наблюдаемое ожидание блокировки и четыре исхода.

```bash
docker compose --env-file .env.example run --rm tools python -m pytest -q -k 'test_A7 or test_A8'
docker compose --env-file .env.example run --rm tools python -m scripts.concurrency
```

## Отчёты

Покажите Q5 `route-sales` и Q6 `purchase-funnel` на периоде данных в вашей базе. Q5 использует параметры `date_from` и `date_to` с часовым поясом, Q6 принимает UTC-даты. Для числовой сверки есть изолированный профиль `analytics` и тест `test_controlled_reports_q5_q6_q7_q8_and_materialized`.

Получите `daily-payments` перед обновлением и после. Для наглядной демонстрации подтвердите новую попытку между последним обновлением и первым запросом сводки.

```bash
docker compose --env-file .env.example run --rm tools python -m scripts.refresh_payments
```

Откройте [таблицу и сохранённые планы](benchmarks/results.md) для Q1–Q3. Покажите считывание диапазона по индексу рейсов, поиск заказов по покупателю и упорядоченный доступ к открытым обращениям. В обоих вариантах индексы целостности и результаты запросов одинаковы. Расходы на запись и детализация планов описаны в [разборе индексов](benchmarks/indexes.md).
