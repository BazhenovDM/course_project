# Схема PostgreSQL

Все таблицы находятся в схеме `air`. Инфраструктурная таблица `schema_migrations` хранит применённые версии. Диаграмма показывает 13 основных таблиц, историю событий и технический аудит. Метки PK и FK обозначают первичный и внешний ключи. Составные ключи и частичные уникальные индексы перечислены ниже.

```mermaid
erDiagram
    AIRLINES ||--o{ FLIGHTS : "перевозчик"
    AIRPORTS ||--o{ FLIGHTS : "отправление"
    AIRPORTS ||--o{ FLIGHTS : "прибытие"
    FLIGHTS ||--o{ FLIGHT_OFFERS : "тарифы"
    CUSTOMERS ||--o{ PASSENGERS : "карточки"
    CUSTOMERS ||--o{ ORDERS : "покупки"
    PASSENGERS ||--o{ ORDERS : "пассажир заказа"
    ORDERS ||--|| ORDER_TERMS : "снимок"
    FLIGHT_OFFERS ||--o{ ORDER_TERMS : "источник снимка"
    ORDERS ||--|{ SUPPLIER_OPERATIONS : "удержание и выпуск"
    ORDERS ||--o| HOLDS : "подтвержденное удержание"
    SUPPLIER_OPERATIONS ||--o| HOLDS : "операция hold"
    ORDERS ||--o{ PAYMENT_ATTEMPTS : "попытки оплаты"
    ORDERS ||--o| TICKETS : "выпущенный билет"
    SUPPLIER_OPERATIONS ||--o| TICKETS : "операция issue"
    ORDERS ||--o{ SUPPORT_CASES : "сверка"
    SUPPLIER_OPERATIONS o|--o{ SUPPORT_CASES : "источник поставщика"
    PAYMENT_ATTEMPTS o|--o{ SUPPORT_CASES : "источник оплаты"
    ORDERS ||--|{ ORDER_EVENTS : "хронология"
    SUPPLIER_OPERATIONS o|--o{ ORDER_EVENTS : "событие поставщика"
    PAYMENT_ATTEMPTS o|--o{ ORDER_EVENTS : "событие оплаты"
    SUPPORT_CASES o|--o{ ORDER_EVENTS : "событие сверки"
    ORDERS ||..o{ AUDIT_LOG : "аудит без FK"
    PAYMENT_ATTEMPTS ||..o{ AUDIT_LOG : "аудит без FK"

    AIRPORTS {
        bigint id PK
        text iata UK
        text name
        text city
        text time_zone
    }
    AIRLINES {
        bigint id PK
        text code UK
        text name
    }
    FLIGHTS {
        bigint id PK
        bigint airline_id FK
        text flight_number
        bigint origin_airport_id FK
        bigint destination_airport_id FK
        timestamptz departure_at
        timestamptz arrival_at
    }
    FLIGHT_OFFERS {
        bigint id PK
        bigint flight_id FK
        text fare_code
        numeric price
        text currency
        text fare_terms
        bigint version
        boolean is_active
    }
    CUSTOMERS {
        bigint id PK
        text name
        text email UK
    }
    PASSENGERS {
        bigint id PK
        bigint customer_id FK
        text name
        date birth_date
    }
    ORDERS {
        bigint id PK
        bigint customer_id FK
        bigint passenger_id FK
        enum state
        timestamptz created_at
    }
    ORDER_TERMS {
        bigint order_id PK, FK
        bigint offer_id FK
        bigint offer_version
        numeric price
        text currency
        text fare_terms
        timestamptz accepted_at
    }
    SUPPLIER_OPERATIONS {
        bigint id PK
        bigint order_id FK
        enum kind
        enum state
        timestamptz registered_at
        timestamptz result_at
        text confirmation_ref
        text decline_reason
    }
    HOLDS {
        bigint order_id PK, FK
        bigint operation_id FK, UK
        text hold_number UK
        timestamptz confirmed_at
        timestamptz expires_at
    }
    PAYMENT_ATTEMPTS {
        bigint id PK
        bigint order_id FK
        uuid request_key
        text provider_payment_id UK
        enum state
        timestamptz registered_at
        timestamptz result_at
        numeric amount
        text currency
    }
    TICKETS {
        bigint order_id PK, FK
        bigint operation_id FK, UK
        text ticket_number UK
        timestamptz registered_at
    }
    SUPPORT_CASES {
        bigint id PK
        bigint order_id FK
        enum reason
        bigint supplier_operation_id FK
        bigint payment_attempt_id FK
        enum state
        timestamptz opened_at
        timestamptz resolved_at
        text resolution
    }
    ORDER_EVENTS {
        bigint id PK
        bigint order_id FK
        text code
        timestamptz occurred_at
        bigint supplier_operation_id FK
        bigint payment_attempt_id FK
        bigint support_case_id FK
        text basis
    }
    AUDIT_LOG {
        bigint id PK
        text entity
        bigint entity_id
        text operation
        timestamptz occurred_at
        jsonb previous_values
        jsonb new_values
    }
```

Между пассажирами и вылетами существует M:N через `passengers → orders → order_terms → flight_offers → flights`. Один пассажир может купить билеты на разные рейсы. Один вылет доступен нескольким пассажирам. Снимок имеет связь 1:1 с заказом через PK и команду создания заказа. Билет и удержание имеют по ноль или одной строке на заказ. Количество платёжных попыток может быть больше одной после известных отказов. Команда заказа создаёт одну операцию удержания. Выпуск даёт максимум ещё одну операцию.

## Ключи и функциональные зависимости

| Отношение | Ключи и зависимые данные |
|---|---|
| `airports` | `id` и `iata` определяют название, город и часовой пояс |
| `airlines` | `id` и `code` определяют название перевозчика |
| `flights` | `id` и `(airline_id, flight_number, departure_at)` определяют вылет, его маршрут и прибытие |
| `flight_offers` | `id` и `(flight_id, fare_code)` определяют текущую цену, валюту, условия, версию и доступность |
| `customers` | `id` и нормализованный `email` определяют профиль покупателя |
| `passengers` | `id` определяет покупателя, имя и дату рождения. `(customer_id, id)` служит ключом для проверки владельца |
| `orders` | `id` определяет покупателя, пассажира, состояние и время создания |
| `order_terms` | `order_id` определяет оферту, принятую версию, сумму, текст, валюту и время согласия |
| `supplier_operations` | `id` и `(order_id, kind)` определяют операцию и её результат |
| `holds` | `order_id`, `hold_number` и `operation_id` определяют подтверждение и срок действия |
| `payment_attempts` | `id`, `(order_id, request_key)` и `provider_payment_id` определяют условия попытки и результат |
| `tickets` | `order_id`, `ticket_number` и `operation_id` определяют один билет |
| `support_cases` | `id` определяет причину, заказ, исходную операцию, состояние и результат сверки |
| `order_events` | `id` определяет заказ, действие, время и ссылки на основание |
| `audit_log` | `id` определяет событие аудита в JSONB. Ссылка логическая и сохраняет аудит удалённой сущности |

В схеме разделены справочники, сущности заказа и факты его исполнения. Неключевые сведения об аэропортах и перевозчиках хранятся в соответствующих справочниках. Пассажир и маршрут билета выводятся по связям. Цена принятой версии, результат оплаты и номер билета имеют разные источники и разный жизненный цикл.

При нормализации к 3НФ сохранены следующие зависимости ради истории и целостности.

- `orders.customer_id` известен через пассажира, но нужен для поиска заказов и проверки владельца. Составной FK `(customer_id, passenger_id)` обеспечивает согласованность.
- `support_cases.order_id` и `order_events.order_id` поддерживают историю заказа и события, у которых основанием выступает сам заказ. Для дочерних записей составной FK `(order_id, id)` указывает на тот же заказ.
- У заказа хранятся согласованные условия, а у предложения текущие. При повторном запросе оплаты сумма берётся из снимка. Сумма попытки остаётся параметром принятого платёжного запроса для последующей сверки.
- `mv_daily_payments` хранит производную сводку по UTC-дню подтверждения. Результат отражает состояние на момент последнего обновления.

## Контроль целостности

- Идентификаторы самостоятельных сущностей используют `bigint GENERATED ALWAYS AS IDENTITY`. Предметные FK используют `ON DELETE RESTRICT` и стандартное `ON UPDATE NO ACTION`. Связанные записи сохраняют прослеживаемость, а запись без входящих ссылок доступна для удаления.
- `CHECK` ограничивает код IATA, положительную конечную цену, RUB, разницу аэропортов, порядок времён и заполненность полей результата. Цена проверяется до преобразования в `numeric(12,2)` в API и импорте. Финансовая команда SQL проверяет точность входного `numeric`, ссылку и валюту.
- Строка `payment_attempts` с `pending`, `unknown` или `confirmed` участвует в частичном уникальном индексе по заказу. Второй частичный уникальный индекс ограничивает открытые обращения. Индексы целостности сохранены во всех замерах.
- Триггер тарифа повышает версию при смене цены, условий или доступности и блокирует перепривязку. Триггеры удержания и билета проверяют состояние, вид и принадлежность исходной операции. Для билета также требуется подтверждение оплаты. Триггер обращения проверяет вид связанной операции.
- Команда создания заказа держит `FOR SHARE` на карточке пассажира, предложении и вылете до фиксации снимка. Обновление вылета и карточки получает несовместимую блокировку строки. Триггер после ожидания видит новый заказ или проверяет уже сохранённые ссылки. Это защищает имя и дату рождения пассажира, маршрут, расписание, номер и перевозчика использованного рейса.
- В версии `0001` каждое предложение доступно по определению. Версия `0002` добавляет `is_active NOT NULL DEFAULT true` и меняет проверку каталога и версии. Тест сохраняет из v1 идентификаторы, значения и связи. Версия `0003` добавляет индексы чтения по результатам эксперимента.
