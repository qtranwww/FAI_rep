from typing import Any, Dict, List

from .db import connect, read_database_config
from .prompt_adapter import adapt_root_prompt
from .query_builder import build_publication_count_query


def create_root_analysis(prompt: str) -> Dict[str, Any]:
    plan = adapt_root_prompt(prompt)
    sql, parameters = build_publication_count_query(plan)

    with connect(read_database_config()) as connection:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(sql, parameters)
        rows = cursor.fetchall()
        cursor.execute(
            """
            SELECT provider, institution_id, institution_ror,
                   requested_from_year, requested_to_year, completed_at,
                   imported_work_count, source_filter
            FROM snapshot_imports
            WHERE status = 'completed'
            ORDER BY completed_at DESC, id DESC
            LIMIT 1
            """
        )
        provenance = cursor.fetchone()
        cursor.close()

    if provenance is None:
        raise RuntimeError("No completed OpenAlex snapshot is available")

    counts = {int(row["year"]): int(row["publication_count"]) for row in rows}
    data: List[Dict[str, int]] = [
        {"year": year, "publicationCount": counts.get(year, 0)}
        for year in range(plan.from_year, plan.to_year + 1)
    ]
    completed_at = provenance["completed_at"]

    return {
        "title": "FSU publications by year",
        "description": "Distinct works in the local OpenAlex snapshot.",
        "sourceLabel": "OpenAlex snapshot",
        "data": data,
        "plan": {
            "source": plan.source,
            "dimension": plan.dimension,
            "metric": plan.metric,
            "chartType": "line",
            "fixedPredicates": [
                {
                    "field": "publication_year",
                    "operator": "between",
                    "value": {
                        "startYear": plan.from_year,
                        "endYear": plan.to_year,
                    },
                }
            ],
            "linkedDimension": None,
        },
        "provenance": {
            "provider": provenance["provider"],
            "institutionId": provenance["institution_id"],
            "institutionRor": provenance["institution_ror"],
            "fromYear": provenance["requested_from_year"],
            "toYear": provenance["requested_to_year"],
            "completedAt": (
                completed_at.isoformat() if completed_at else None
            ),
            "importedWorkCount": provenance["imported_work_count"],
            "sourceFilter": provenance["source_filter"],
        },
    }
