SELECT publication_year AS year,
       COUNT(DISTINCT openalex_id) AS publication_count
FROM works
WHERE publication_year BETWEEN 2020 AND 2025
GROUP BY publication_year
ORDER BY publication_year;

SELECT provider,
       institution_id,
       institution_ror,
       institution_name,
       requested_from_year,
       requested_to_year,
       source_filter,
       completed_at,
       reported_work_count,
       imported_work_count,
       status
FROM snapshot_imports
ORDER BY id DESC
LIMIT 1;
