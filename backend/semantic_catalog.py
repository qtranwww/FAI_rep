from dataclasses import asdict, dataclass
from typing import Any, Dict, Optional, Tuple


@dataclass(frozen=True)
class FieldSpec:
    field_id: str
    value_type: str
    role: str
    grain: str
    relationship: Optional[str] = None
    nullable: bool = False
    description: str = ""


@dataclass(frozen=True)
class MeasureSpec:
    measure_id: str
    source_field: str
    aggregations: Tuple[str, ...]
    null_policy: str
    description: str


@dataclass(frozen=True)
class RelationshipSpec:
    relationship_id: str
    from_grain: str
    to_grain: str
    cardinality: str
    description: str


FIELDS: Dict[str, FieldSpec] = {
    "work_id": FieldSpec("work_id", "text", "record_id", "work"),
    "publication": FieldSpec("publication", "text", "dimension", "work"),
    "publication_year": FieldSpec(
        "publication_year", "integer", "dimension", "work"
    ),
    "cited_by_count": FieldSpec(
        "cited_by_count",
        "integer",
        "record_attribute",
        "work",
        description="OpenAlex cited-by count at snapshot time.",
    ),
    "open_access_status": FieldSpec(
        "open_access_status",
        "category",
        "dimension",
        "work",
        nullable=True,
        description="Exclusive open, closed, or unknown snapshot partition.",
    ),
    "research_field": FieldSpec(
        "research_field",
        "category",
        "dimension",
        "work_field",
        relationship="primary_field",
        description="Exactly one imported primary field per related work.",
    ),
    "author": FieldSpec(
        "author",
        "category",
        "dimension",
        "author_work",
        relationship="authorship",
        description=(
            "An author-work relation. Author groups overlap under coauthorship; the sum of "
            "per-author distinct-work counts is author-work pairs, not unique publications."
        ),
    ),
    "authorship.is_fsu_affiliated": FieldSpec(
        "authorship.is_fsu_affiliated",
        "boolean",
        "relationship_attribute",
        "author_work",
        relationship="authorship",
        description=(
            "FSU affiliation recorded for that author on that work at publication time. "
            "FSU author productivity counts distinct authorized works per qualifying author."
        ),
    ),
    "citation_bin": FieldSpec(
        "citation_bin", "category", "derived_dimension", "work"
    ),
}


MEASURES: Dict[str, MeasureSpec] = {
    "work_count": MeasureSpec(
        "work_count",
        "work_id",
        ("count_distinct",),
        "never_null",
        (
            "Distinct works at each displayed analytical mark. For author grouping this is "
            "distinct authorized works per author; coauthored works legitimately occur in "
            "multiple author groups."
        ),
    ),
    "citation": MeasureSpec(
        "citation",
        "cited_by_count",
        ("raw", "avg", "sum"),
        "source_non_null",
        "Snapshot OpenAlex cited-by count; AVG and SUM retain equal values.",
    ),
    "open_access_percentage": MeasureSpec(
        "open_access_percentage",
        "work_id",
        ("percentage",),
        "null_when_denominator_zero",
        "Distinct-work share including unknown access in the denominator.",
    ),
    "publication_growth": MeasureSpec(
        "publication_growth",
        "work_id",
        ("growth",),
        "null_for_first_or_zero_prior_year",
        "Calendar-year change in distinct-work count.",
    ),
}


RELATIONSHIPS: Dict[str, RelationshipSpec] = {
    "primary_field": RelationshipSpec(
        "primary_field",
        "work",
        "work_field",
        "zero_or_one",
        "Imported primary-field membership from work_primary_fields.",
    ),
    "authorship": RelationshipSpec(
        "authorship",
        "work",
        "author_work",
        "one_to_many",
        "Imported author-work relation; cannot add works to scope.",
    ),
    "fsu_collaboration": RelationshipSpec(
        "fsu_collaboration",
        "work",
        "author_work",
        "one_to_many",
        "Non-FSU authors on a work having at least one FSU-affiliated author.",
    ),
}


OPERATORS = {
    "between",
    "eq",
    "in",
    "gte",
    "gt",
    "lte",
    "lt",
}
CHART_TYPES = {"line", "bar", "scatter", "donut"}
DERIVED_OPERATIONS = {"single_ranked_fsu_author", "bin", "percentage", "growth"}
SELECTION_ENCODINGS = {
    "publication_year": ("startYear", "endYear"),
    "cited_by_count": ("minCitations", "maxCitations"),
    "category": ("categoryKeys",),
}


BLOCKED_CAPABILITIES = {
    "current_fsu_employment": (
        "The snapshot records affiliation on each authorship, not current employment."
    ),
    "publisher": "No normalized publisher table or publisher field is imported.",
    "institution_network": (
        "Authorship institutions beyond the stored FSU flag are not normalized."
    ),
}


def capability_description() -> Dict[str, Any]:
    return {
        "catalogVersion": 1,
        "snapshotYears": [2020, 2025],
        "fields": {key: asdict(value) for key, value in FIELDS.items()},
        "measures": {key: asdict(value) for key, value in MEASURES.items()},
        "relationships": {
            key: asdict(value) for key, value in RELATIONSHIPS.items()
        },
        "operators": sorted(OPERATORS),
        "chartTypes": sorted(CHART_TYPES),
        "derivedOperations": sorted(DERIVED_OPERATIONS),
        "selectionEncodings": SELECTION_ENCODINGS,
        "countEvidenceSemantics": {
            "effectiveScopeCount": "Distinct input works after fixed predicates and linked selection.",
            "contributingWorkCount": "Distinct union of represented contributing work IDs.",
            "perMarkDistinctWorkCount": "Distinct lineage works for one displayed mark.",
            "authorWorkPairs": (
                "Sum of per-author counts; may exceed the contributing-work union because "
                "coauthored works belong to multiple author groups."
            ),
        },
        "specializedOperations": {
            "single_ranked_fsu_author": {
                "result": "Exactly one author-derived work population",
                "rankingMetric": "Distinct works",
                "affiliationConvention": "FSU-affiliated on the authorship at publication time",
                "constraint": (
                    "Use only to analyze the works of the single most/least productive author; "
                    "ordinary Top N author ranking uses dimension author, sort and top-level limit."
                ),
            }
        },
        "blocked": BLOCKED_CAPABILITIES,
    }
