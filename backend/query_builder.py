from dataclasses import dataclass
from typing import Any, List, Optional, Tuple


@dataclass(frozen=True)
class PublicationCountPlan:
    source: str = "works"
    from_year: int = 2020
    to_year: int = 2025
    dimension: str = "publication_year"
    metric: str = "distinct_work_count"


@dataclass(frozen=True)
class CategoryRootPlan:
    tool_id: str = "research_fields"
    from_year: int = 2020
    to_year: int = 2025
    limit: int = 10
    dimension: str = "research_field"
    metric: str = "distinct_work_count"


@dataclass(frozen=True)
class ScatterRootPlan:
    tool_id: str = "citation_scatter"
    from_year: int = 2020
    to_year: int = 2025
    x_dimension: str = "publication_year"
    y_dimension: str = "cited_by_count"
    grain: str = "work"


@dataclass(frozen=True)
class ProportionRootPlan:
    tool_id: str = "open_access_breakdown"
    from_year: int = 2020
    to_year: int = 2025
    dimension: str = "open_access_status"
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


def build_category_root_query(
    plan: CategoryRootPlan,
) -> Tuple[str, List[Any]]:
    if plan.tool_id != "research_fields":
        raise ValueError("Unsupported categorical Root tool")
    if plan.dimension != "research_field":
        raise ValueError("Unsupported categorical Root dimension")
    if plan.metric != "distinct_work_count":
        raise ValueError("Unsupported categorical Root metric")
    if plan.from_year > plan.to_year:
        raise ValueError("Invalid year range")
    if plan.from_year < 2020 or plan.to_year > 2025:
        raise ValueError("Root year bounds must be inside 2020-2025")
    if plan.limit not in {3, 5, 10, 20}:
        raise ValueError("Unsupported result limit")

    sql = f"""
        SELECT field.openalex_id AS category_key,
               field.display_name AS label,
               COUNT(DISTINCT work.openalex_id) AS value
        FROM works work
        JOIN work_primary_fields relation
          ON relation.work_id = work.openalex_id
        JOIN research_fields field
          ON field.openalex_id = relation.field_id
        WHERE work.publication_year BETWEEN %s AND %s
        GROUP BY field.openalex_id, field.display_name
        ORDER BY value DESC, label ASC
        LIMIT {plan.limit}
    """
    return sql, [plan.from_year, plan.to_year]


def build_scatter_root_query(
    plan: ScatterRootPlan,
) -> Tuple[str, List[Any]]:
    if plan.tool_id != "citation_scatter":
        raise ValueError("Unsupported scatter Root tool")
    if plan.x_dimension != "publication_year":
        raise ValueError("Unsupported scatter X dimension")
    if plan.y_dimension != "cited_by_count":
        raise ValueError("Unsupported scatter Y dimension")
    if plan.grain != "work":
        raise ValueError("Scatter Root must use work grain")
    if plan.from_year > plan.to_year:
        raise ValueError("Invalid year range")
    if plan.from_year < 2020 or plan.to_year > 2025:
        raise ValueError("Root year bounds must be inside 2020-2025")

    sql = """
        SELECT openalex_id AS work_key,
               COALESCE(title, openalex_id) AS label,
               publication_year,
               cited_by_count
        FROM works
        WHERE publication_year BETWEEN %s AND %s
        ORDER BY publication_year, cited_by_count, openalex_id
    """
    return sql, [plan.from_year, plan.to_year]


def build_proportion_root_query(
    plan: ProportionRootPlan,
) -> Tuple[str, List[Any]]:
    if plan.tool_id != "open_access_breakdown":
        raise ValueError("Unsupported proportion Root tool")
    if plan.dimension != "open_access_status":
        raise ValueError("Unsupported proportion Root dimension")
    if plan.metric != "distinct_work_count":
        raise ValueError("Unsupported proportion Root metric")
    if plan.from_year > plan.to_year:
        raise ValueError("Invalid year range")
    if plan.from_year < 2020 or plan.to_year > 2025:
        raise ValueError("Root year bounds must be inside 2020-2025")

    sql = """
        SELECT CASE
                   WHEN is_open_access = TRUE THEN 'open'
                   WHEN is_open_access = FALSE THEN 'closed'
                   ELSE 'unknown'
               END AS category_key,
               CASE
                   WHEN is_open_access = TRUE THEN 'Open access'
                   WHEN is_open_access = FALSE THEN 'Closed access'
                   ELSE 'Unknown'
               END AS label,
               COUNT(DISTINCT openalex_id) AS value
        FROM works
        WHERE publication_year BETWEEN %s AND %s
        GROUP BY category_key, label
        ORDER BY FIELD(category_key, 'open', 'closed', 'unknown')
    """
    return sql, [plan.from_year, plan.to_year]


@dataclass(frozen=True)
class ChildAnalysisPlan:
    tool_id: str
    root_artifact_id: str
    from_year: Optional[int] = None
    to_year: Optional[int] = None
    min_citations: Optional[int] = None
    max_citations: Optional[int] = None
    category_keys: Optional[Tuple[str, ...]] = None
    limit: Optional[int] = 10


def build_child_analysis_query(
    plan: ChildAnalysisPlan,
) -> Tuple[str, List[Any]]:
    if plan.tool_id not in {
        "author_productivity",
        "research_fields",
        "citation_impact",
        "citation_scatter",
        "open_access_breakdown",
        "publication_count_by_year",
    }:
        raise ValueError("Unsupported analysis tool")
    if (plan.from_year is None) != (plan.to_year is None):
        raise ValueError("Both selection bounds are required")
    if (
        plan.from_year is not None
        and plan.to_year is not None
        and plan.from_year > plan.to_year
    ):
        raise ValueError("Invalid selection range")
    if (plan.min_citations is None) != (plan.max_citations is None):
        raise ValueError("Both citation bounds are required")
    if (
        plan.min_citations is not None
        and plan.max_citations is not None
        and (
            plan.min_citations < 0
            or plan.min_citations > plan.max_citations
        )
    ):
        raise ValueError("Invalid citation range")
    if plan.category_keys is not None and not plan.category_keys:
        raise ValueError("Category selection cannot be empty")
    if plan.category_keys is not None and (
        plan.from_year is not None or plan.min_citations is not None
    ):
        raise ValueError("Year and category selections cannot be combined")
    if plan.tool_id in {
        "citation_scatter",
        "open_access_breakdown",
        "publication_count_by_year",
    }:
        if plan.limit is not None:
            raise ValueError("This analysis cannot define a result limit")
    elif plan.limit not in {3, 5, 10, 20}:
        raise ValueError("Unsupported result limit")

    if plan.tool_id == "author_productivity":
        relationship = "JOIN work_authors relation ON relation.work_id = scope.work_id"
        entity_join = "JOIN authors entity ON entity.openalex_id = relation.author_id"
        relationship_filter = "AND relation.is_fsu_affiliated = TRUE"
    elif plan.tool_id == "research_fields":
        relationship = (
            "JOIN work_primary_fields relation ON relation.work_id = scope.work_id"
        )
        entity_join = (
            "JOIN research_fields entity ON entity.openalex_id = relation.field_id"
        )
        relationship_filter = ""
    else:
        relationship = ""
        entity_join = ""
        relationship_filter = ""

    parameters: List[Any] = [plan.root_artifact_id]
    selection_sql = ""
    if plan.from_year is not None and plan.to_year is not None:
        selection_sql = "AND work.publication_year BETWEEN %s AND %s"
        parameters.extend([plan.from_year, plan.to_year])
        if plan.min_citations is not None and plan.max_citations is not None:
            selection_sql += " AND work.cited_by_count BETWEEN %s AND %s"
            parameters.extend([plan.min_citations, plan.max_citations])
    elif plan.category_keys is not None:
        placeholders = ", ".join(["%s"] * len(plan.category_keys))
        selection_sql = f"AND scope.mark_key IN ({placeholders})"
        parameters.extend(plan.category_keys)

    if plan.tool_id == "citation_impact":
        sql = f"""
            SELECT work.openalex_id AS category_key,
                   COALESCE(work.title, work.openalex_id) AS label,
                   work.cited_by_count AS value
            FROM artifact_mark_membership scope
            JOIN works work ON work.openalex_id = scope.work_id
            WHERE scope.artifact_id = %s
              {selection_sql}
            GROUP BY work.openalex_id, work.title, work.cited_by_count
            ORDER BY value DESC, label ASC
            LIMIT {plan.limit}
        """
        return sql, parameters

    if plan.tool_id == "publication_count_by_year":
        sql = f"""
            SELECT work.publication_year AS year,
                   COUNT(DISTINCT scope.work_id) AS publication_count
            FROM artifact_mark_membership scope
            JOIN works work ON work.openalex_id = scope.work_id
            WHERE scope.artifact_id = %s
              {selection_sql}
            GROUP BY work.publication_year
            ORDER BY work.publication_year
        """
        return sql, parameters

    if plan.tool_id == "citation_scatter":
        sql = f"""
            SELECT work.openalex_id AS work_key,
                   COALESCE(work.title, work.openalex_id) AS label,
                   work.publication_year,
                   work.cited_by_count
            FROM artifact_mark_membership scope
            JOIN works work ON work.openalex_id = scope.work_id
            WHERE scope.artifact_id = %s
              {selection_sql}
            GROUP BY work.openalex_id, work.title,
                     work.publication_year, work.cited_by_count
            ORDER BY work.publication_year, work.cited_by_count, work.openalex_id
        """
        return sql, parameters

    if plan.tool_id == "open_access_breakdown":
        sql = f"""
            SELECT CASE
                       WHEN work.is_open_access = TRUE THEN 'open'
                       WHEN work.is_open_access = FALSE THEN 'closed'
                       ELSE 'unknown'
                   END AS category_key,
                   CASE
                       WHEN work.is_open_access = TRUE THEN 'Open access'
                       WHEN work.is_open_access = FALSE THEN 'Closed access'
                       ELSE 'Unknown'
                   END AS label,
                   COUNT(DISTINCT scope.work_id) AS value
            FROM artifact_mark_membership scope
            JOIN works work ON work.openalex_id = scope.work_id
            WHERE scope.artifact_id = %s
              {selection_sql}
            GROUP BY category_key, label
            ORDER BY FIELD(category_key, 'open', 'closed', 'unknown')
        """
        return sql, parameters

    sql = f"""
        SELECT entity.openalex_id AS category_key,
               entity.display_name AS label,
               COUNT(DISTINCT scope.work_id) AS value
        FROM artifact_mark_membership scope
        JOIN works work ON work.openalex_id = scope.work_id
        {relationship}
        {entity_join}
        WHERE scope.artifact_id = %s
          {selection_sql}
          {relationship_filter}
        GROUP BY entity.openalex_id, entity.display_name
        ORDER BY value DESC, label ASC
        LIMIT {plan.limit}
    """
    return sql, parameters
