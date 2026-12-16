import unittest

from backend.analysis_service import (
    replace_linked_selection,
    selection_bounds,
    validate_root_selection,
)
from backend.prepare_analysis_data import is_fsu_affiliated
from backend.prompt_adapter import adapt_root_prompt
from backend.query_builder import (
    ChildAnalysisPlan,
    PublicationCountPlan,
    build_child_analysis_query,
    build_publication_count_query,
)


class QueryBuilderTest(unittest.TestCase):
    def test_filter_replaces_linked_selection_and_preserves_fixed_plan(self) -> None:
        stored_plan = {
            "toolId": "research_fields",
            "fixedPredicates": [{"field": "work_type", "value": "article"}],
            "linkedSelection": {"startYear": 2020, "endYear": 2021},
            "limit": 10,
        }

        updated = replace_linked_selection(
            stored_plan,
            {"startYear": 2024, "endYear": 2025},
        )

        self.assertEqual(
            updated["linkedSelection"],
            {"startYear": 2024, "endYear": 2025},
        )
        self.assertEqual(updated["fixedPredicates"], stored_plan["fixedPredicates"])
        self.assertEqual(updated["limit"], 10)

    def test_filter_selection_must_be_valid_and_inside_root(self) -> None:
        root_plan = {
            "fixedPredicates": [
                {
                    "value": {"startYear": 2020, "endYear": 2025},
                }
            ]
        }
        self.assertEqual(
            selection_bounds({"startYear": 2023, "endYear": 2024}, required=True),
            (2023, 2024),
        )
        validate_root_selection(root_plan, 2023, 2024)
        with self.assertRaises(ValueError):
            selection_bounds({"startYear": 2025, "endYear": 2024}, required=True)
        with self.assertRaises(ValueError):
            validate_root_selection(root_plan, 2019, 2024)

    def test_fsu_affiliation_accepts_direct_and_child_institutions(self) -> None:
        self.assertTrue(
            is_fsu_affiliated(
                {
                    "institutions": [
                        {"id": "https://openalex.org/I103163165", "lineage": []}
                    ]
                }
            )
        )
        self.assertTrue(
            is_fsu_affiliated(
                {
                    "institutions": [
                        {
                            "id": "https://openalex.org/I123",
                            "lineage": ["I103163165"],
                        }
                    ]
                }
            )
        )
        self.assertFalse(
            is_fsu_affiliated(
                {
                    "institutions": [
                        {"id": "https://openalex.org/I456", "lineage": []}
                    ]
                }
            )
        )

    def test_query_uses_distinct_work_ids_and_bound_parameters(self) -> None:
        sql, parameters = build_publication_count_query(PublicationCountPlan())

        self.assertIn("COUNT(DISTINCT openalex_id)", sql)
        self.assertIn("publication_year BETWEEN %s AND %s", sql)
        self.assertEqual(parameters, [2020, 2025])

    def test_prompt_adapter_accepts_reference_prompt_and_demo_alias(self) -> None:
        self.assertEqual(adapt_root_prompt("demo"), PublicationCountPlan())
        self.assertEqual(
            adapt_root_prompt(
                "Show the number of FSU publications by year from 2020 to 2025."
            ),
            PublicationCountPlan(),
        )

    def test_prompt_adapter_rejects_other_intents(self) -> None:
        with self.assertRaises(ValueError):
            adapt_root_prompt("forecast publications")

    def test_author_tool_is_restricted_to_root_and_counts_distinct_works(self) -> None:
        sql, parameters = build_child_analysis_query(
            ChildAnalysisPlan(
                tool_id="author_productivity",
                root_artifact_id="root-id",
                from_year=2020,
                to_year=2022,
            )
        )

        self.assertIn("artifact_mark_membership scope", sql)
        self.assertIn("COUNT(DISTINCT scope.work_id)", sql)
        self.assertIn("JOIN work_authors", sql)
        self.assertIn("relation.is_fsu_affiliated = TRUE", sql)
        self.assertIn("work.publication_year BETWEEN %s AND %s", sql)
        self.assertEqual(parameters, ["root-id", 2020, 2022])

    def test_field_tool_uses_primary_field_relationship(self) -> None:
        sql, parameters = build_child_analysis_query(
            ChildAnalysisPlan(
                tool_id="research_fields",
                root_artifact_id="root-id",
            )
        )

        self.assertIn("JOIN work_primary_fields", sql)
        self.assertIn("JOIN research_fields", sql)
        self.assertEqual(parameters, ["root-id"])

    def test_unknown_tool_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            build_child_analysis_query(
                ChildAnalysisPlan(
                    tool_id="raw_sql",
                    root_artifact_id="root-id",
                )
            )


if __name__ == "__main__":
    unittest.main()
