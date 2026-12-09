SELECT kind, count(*) AS operation_count,
    count(*) FILTER (WHERE state = 'confirmed') AS confirmed_count,
    count(*) FILTER (WHERE state = 'declined') AS declined_count,
    count(*) FILTER (WHERE state = 'unknown') AS unknown_count,
    count(*) FILTER (WHERE state = 'pending') AS pending_count,
    avg(result_at - registered_at) AS average_result_time
FROM supplier_operations
WHERE registered_at >= (%(date_from)s::date::timestamp AT TIME ZONE 'UTC')
    AND registered_at < (%(date_to)s::date::timestamp AT TIME ZONE 'UTC')
GROUP BY kind ORDER BY kind
LIMIT %(limit)s OFFSET %(offset)s
