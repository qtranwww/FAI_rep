import json
from typing import Any, Dict, Iterable, Optional, Tuple

from .db import connect, initialize_database, read_database_config


FSU_OPENALEX_ID = "I103163165"


def openalex_key(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not value:
        return None
    return value.rsplit("/", 1)[-1]


def is_fsu_affiliated(authorship: Dict[str, Any]) -> bool:
    for institution in authorship.get("institutions") or []:
        institution_ids = [institution.get("id"), *(institution.get("lineage") or [])]
        if FSU_OPENALEX_ID in {
            key for value in institution_ids if (key := openalex_key(value))
        }:
            return True
    return False


def iter_authors(
    work: Dict[str, Any],
) -> Iterable[Tuple[str, str, str, bool, bool]]:
    for authorship in work.get("authorships") or []:
        author = authorship.get("author") or {}
        author_id = openalex_key(author.get("id"))
        display_name = author.get("display_name")
        if author_id and isinstance(display_name, str) and display_name:
            yield (
                author_id,
                display_name,
                str(authorship.get("author_position") or ""),
                bool(authorship.get("is_corresponding")),
                is_fsu_affiliated(authorship),
            )


def primary_field(work: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    field = (work.get("primary_topic") or {}).get("field") or {}
    field_id = openalex_key(field.get("id"))
    display_name = field.get("display_name")
    if field_id and isinstance(display_name, str) and display_name:
        return field_id, display_name
    return None


def main() -> None:
    config = read_database_config()
    initialize_database(config)

    author_count = 0
    authorship_count = 0
    field_count = 0
    field_link_count = 0

    with connect(config) as connection:
        read_cursor = connection.cursor(dictionary=True, buffered=True)
        write_cursor = connection.cursor()
        write_cursor.execute(
            "SHOW COLUMNS FROM work_authors LIKE 'is_fsu_affiliated'"
        )
        if write_cursor.fetchone() is None:
            write_cursor.execute(
                """
                ALTER TABLE work_authors
                ADD COLUMN is_fsu_affiliated BOOLEAN NOT NULL DEFAULT FALSE
                """
            )
        write_cursor.execute("DELETE FROM work_authors")
        write_cursor.execute("DELETE FROM work_primary_fields")
        write_cursor.execute("DELETE FROM authors")
        write_cursor.execute("DELETE FROM research_fields")
        read_cursor.execute("SELECT openalex_id, raw_json FROM works")

        for row in read_cursor:
            raw_json = row["raw_json"]
            work = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
            work_id = row["openalex_id"]

            for (
                author_id,
                display_name,
                position,
                corresponding,
                fsu_affiliated,
            ) in iter_authors(work):
                write_cursor.execute(
                    """
                    INSERT INTO authors (openalex_id, display_name)
                    VALUES (%s, %s)
                    ON DUPLICATE KEY UPDATE display_name = VALUES(display_name)
                    """,
                    [author_id, display_name],
                )
                write_cursor.execute(
                    """
                    INSERT INTO work_authors
                        (work_id, author_id, author_position,
                         is_corresponding, is_fsu_affiliated)
                    VALUES (%s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        author_position = VALUES(author_position),
                        is_corresponding = VALUES(is_corresponding),
                        is_fsu_affiliated = VALUES(is_fsu_affiliated)
                    """,
                    [
                        work_id,
                        author_id,
                        position,
                        corresponding,
                        fsu_affiliated,
                    ],
                )
                authorship_count += 1

            field = primary_field(work)
            if field:
                field_id, display_name = field
                write_cursor.execute(
                    """
                    INSERT INTO research_fields (openalex_id, display_name)
                    VALUES (%s, %s)
                    ON DUPLICATE KEY UPDATE display_name = VALUES(display_name)
                    """,
                    [field_id, display_name],
                )
                write_cursor.execute(
                    """
                    INSERT INTO work_primary_fields (work_id, field_id)
                    VALUES (%s, %s)
                    ON DUPLICATE KEY UPDATE field_id = VALUES(field_id)
                    """,
                    [work_id, field_id],
                )
                field_link_count += 1

        write_cursor.execute("SELECT COUNT(*) FROM authors")
        author_count = int(write_cursor.fetchone()[0])
        write_cursor.execute("SELECT COUNT(*) FROM research_fields")
        field_count = int(write_cursor.fetchone()[0])
        connection.commit()
        read_cursor.close()
        write_cursor.close()

    print(f"Prepared {author_count} authors and {authorship_count} authorships.")
    print(
        f"Prepared {field_count} research fields and "
        f"{field_link_count} primary-field links."
    )


if __name__ == "__main__":
    main()
