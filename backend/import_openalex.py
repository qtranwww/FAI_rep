from datetime import datetime, timezone
from getpass import getpass
import json
from typing import Any, Dict, Optional

import requests

from .db import connect, initialize_database, read_database_config


API_BASE_URL = "https://api.openalex.org"
FSU_OPENALEX_ID = "I103163165"
FROM_YEAR = 2020
TO_YEAR = 2025


def _short_id(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    return value.rstrip("/").rsplit("/", 1)[-1]


def _utc_now_for_mysql() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def main() -> None:
    api_key = getpass("OpenAlex API key: ").strip()
    if not api_key:
        raise SystemExit(
            "An OpenAlex API key is required to import more than one page."
        )

    database = read_database_config()
    initialize_database(database)
    session = requests.Session()
    session.headers.update({"User-Agent": "FigureAsInterfaces/phase-05"})

    authentication = {"api_key": api_key}
    institution_response = session.get(
        f"{API_BASE_URL}/institutions/{FSU_OPENALEX_ID}",
        params=authentication,
        timeout=30,
    )
    if institution_response.status_code == 401:
        raise RuntimeError("OpenAlex rejected the API key")
    institution_response.raise_for_status()
    institution = institution_response.json()
    resolved_id = _short_id(institution.get("id"))
    if resolved_id != FSU_OPENALEX_ID:
        raise RuntimeError(
            f"Institution resolved to {resolved_id}, expected "
            f"{FSU_OPENALEX_ID}"
        )
    institution_ror = _short_id(
        institution.get("ror") or (institution.get("ids") or {}).get("ror")
    )
    if not institution_ror:
        raise RuntimeError("OpenAlex did not return the FSU ROR identifier")

    source_filter = (
        f"authorships.institutions.lineage:{FSU_OPENALEX_ID},"
        f"from_publication_date:{FROM_YEAR}-01-01,"
        f"to_publication_date:{TO_YEAR}-12-31"
    )
    import_id: Optional[int] = None

    with connect(database) as connection:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "DELETE FROM works WHERE publication_year BETWEEN %s AND %s",
                (FROM_YEAR, TO_YEAR),
            )
            cursor.execute(
                """
                INSERT INTO snapshot_imports (
                    provider, institution_id, institution_ror,
                    institution_name, requested_from_year,
                    requested_to_year, source_filter, started_at, status
                ) VALUES (
                    'OpenAlex', %s, %s, %s, %s, %s, %s, %s, 'running'
                )
                """,
                (
                    FSU_OPENALEX_ID,
                    institution_ror,
                    institution.get("display_name", "Florida State University"),
                    FROM_YEAR,
                    TO_YEAR,
                    source_filter,
                    _utc_now_for_mysql(),
                ),
            )
            import_id = cursor.lastrowid
            connection.commit()

            cursor_token = "*"
            reported_count: Optional[int] = None
            processed = 0
            while cursor_token:
                response = session.get(
                    f"{API_BASE_URL}/works",
                    params={
                        **authentication,
                        "filter": source_filter,
                        "select": (
                            "id,doi,title,publication_year,publication_date,"
                            "type,cited_by_count,open_access,authorships,"
                            "topics,primary_topic,updated_date"
                        ),
                        "sort": "publication_date:asc",
                        "per_page": 100,
                        "cursor": cursor_token,
                    },
                    timeout=60,
                )
                if response.status_code == 401:
                    raise RuntimeError("OpenAlex rejected the API key")
                response.raise_for_status()
                payload: Dict[str, Any] = response.json()
                meta = payload.get("meta") or {}
                if reported_count is None:
                    reported_count = int(meta.get("count", 0))

                for work in payload.get("results", []):
                    work_id = _short_id(work.get("id"))
                    publication_year = work.get("publication_year")
                    if not work_id or publication_year is None:
                        continue
                    open_access = work.get("open_access") or {}
                    cursor.execute(
                        """
                        INSERT INTO works (
                            openalex_id, doi, title, publication_year,
                            publication_date, work_type, cited_by_count,
                            is_open_access, raw_json, snapshot_import_id,
                            imported_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON DUPLICATE KEY UPDATE
                            doi = VALUES(doi),
                            title = VALUES(title),
                            publication_year = VALUES(publication_year),
                            publication_date = VALUES(publication_date),
                            work_type = VALUES(work_type),
                            cited_by_count = VALUES(cited_by_count),
                            is_open_access = VALUES(is_open_access),
                            raw_json = VALUES(raw_json),
                            snapshot_import_id = VALUES(snapshot_import_id),
                            imported_at = VALUES(imported_at)
                        """,
                        (
                            work_id,
                            work.get("doi"),
                            work.get("title"),
                            int(publication_year),
                            work.get("publication_date"),
                            work.get("type"),
                            int(work.get("cited_by_count") or 0),
                            open_access.get("is_oa"),
                            json.dumps(work, ensure_ascii=False),
                            import_id,
                            _utc_now_for_mysql(),
                        ),
                    )
                    processed += 1

                connection.commit()
                print(f"Imported {processed} of {reported_count or '?'} works.")
                cursor_token = meta.get("next_cursor")

            cursor.execute(
                """
                SELECT COUNT(DISTINCT openalex_id)
                FROM works
                WHERE snapshot_import_id = %s
                """,
                (import_id,),
            )
            imported_count = int(cursor.fetchone()[0])
            cursor.execute(
                """
                UPDATE snapshot_imports
                SET completed_at = %s,
                    reported_work_count = %s,
                    imported_work_count = %s,
                    status = 'completed'
                WHERE id = %s
                """,
                (
                    _utc_now_for_mysql(),
                    reported_count,
                    imported_count,
                    import_id,
                ),
            )
            connection.commit()
            print(f"OpenAlex snapshot completed with {imported_count} works.")
        except Exception as error:
            connection.rollback()
            if import_id is not None:
                cursor.execute(
                    "DELETE FROM works WHERE snapshot_import_id = %s",
                    (import_id,),
                )
                cursor.execute(
                    """
                    UPDATE snapshot_imports
                    SET completed_at = %s, status = 'failed', error_message = %s
                    WHERE id = %s
                    """,
                    (_utc_now_for_mysql(), str(error), import_id),
                )
                connection.commit()
            raise
        finally:
            cursor.close()


if __name__ == "__main__":
    main()
