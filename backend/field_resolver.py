"""Bounded read-only resolution for named catalog values used by operations."""

from copy import deepcopy
from typing import Any, Dict

from .db import connect, read_database_config


def resolve_operation_values(operations: Dict[str, Any]) -> Dict[str, Any]:
    resolved = deepcopy(operations)
    filters = resolved.get("filters", [])
    field_filters = [item for item in filters if item.get("field") == "research_field"]
    if not field_filters:
        return resolved

    requested: list[str] = []
    for item in field_filters:
        if item.get("operator") not in {"eq", "in"}:
            raise ValueError("research_field filters support only eq or in")
        raw = item.get("value")
        values = raw if item.get("operator") == "in" else [raw]
        if (
            not isinstance(values, list) or not 1 <= len(values) <= 50
            or any(not isinstance(value, str) or not value.strip() for value in values)
        ):
            raise ValueError("research_field filters require one to fifty field names or identifiers")
        requested.extend(value.strip() for value in values)

    unique = list(dict.fromkeys(requested))
    placeholders = ", ".join(["%s"] * len(unique))
    with connect(read_database_config()) as connection:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            "SELECT openalex_id, display_name FROM research_fields "
            f"WHERE openalex_id IN ({placeholders}) OR display_name IN ({placeholders}) "
            "ORDER BY openalex_id LIMIT 101",
            [*unique, *unique],
        )
        rows = cursor.fetchall()
        cursor.close()

    def resolve(value: str) -> str:
        exact_ids = [row for row in rows if row["openalex_id"] == value]
        if exact_ids:
            return str(exact_ids[0]["openalex_id"])
        matches = [
            row for row in rows
            if str(row["display_name"]).casefold() == value.casefold()
        ]
        if not matches:
            raise ValueError(f"Unknown research field '{value}' in the imported primary-field catalog")
        identifiers = list(dict.fromkeys(str(row["openalex_id"]) for row in matches))
        if len(identifiers) != 1:
            raise ValueError(
                f"Ambiguous research field '{value}'; use an exact imported field identifier"
            )
        return identifiers[0]

    for item in field_filters:
        if item["operator"] == "in":
            item["value"] = [resolve(value.strip()) for value in item["value"]]
        else:
            item["value"] = resolve(item["value"].strip())
        item["source"] = "relationship"
    return resolved
