from dataclasses import dataclass
from typing import List, Tuple


@dataclass(frozen=True)
class PublicationCountPlan:
    source: str = "works"
    from_year: int = 2020
    to_year: int = 2025
    dimension: str = "publication_year"
    metric: str = "distinct_work_count"


def build_publication_count_query(
    plan: PublicationCountPlan,
) -> Tuple[str, List[int]]:
    if plan.source != "works":
        raise ValueError("Unsupported source")
    if plan.dimension != "publication_year":
        raise ValueError("Unsupported dimension")
    if plan.metric != "distinct_work_count":
        raise ValueError("Unsupported metric")
    if plan.from_year > plan.to_year:
        raise ValueError("Invalid year range")
    if plan.from_year < 1900 or plan.to_year > 2100:
        raise ValueError("Year range is outside the supported bounds")

    sql = """
        SELECT publication_year AS year,
               COUNT(DISTINCT openalex_id) AS publication_count
        FROM works
        WHERE publication_year BETWEEN %s AND %s
        GROUP BY publication_year
        ORDER BY publication_year
    """
    return sql, [plan.from_year, plan.to_year]
