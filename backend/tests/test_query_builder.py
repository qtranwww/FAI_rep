import unittest
from unittest.mock import patch

from backend.analysis_service import (
    replace_linked_selection,
    selection_bounds,
    validate_root_selection,
)
from backend.agent_runtime import (
    AgentExecution,
    AgentOutputError,
    parse_opencode_events,
)
from backend.agent_service import (
    _run_child_planner,
    _validate_child_execution,
    _validate_evaluation,
    _validate_child_plan,
    _validate_intent,
    _validate_root_plan,
    evaluate_creation,
)
from backend.prepare_analysis_data import is_fsu_affiliated
from backend.query_builder import (
    ChildAnalysisPlan,
    PublicationCountPlan,
    build_child_analysis_query,
    build_publication_count_query,
)


class QueryBuilderTest(unittest.TestCase):
    @staticmethod
    def agent_execution(agent: str, output: dict) -> AgentExecution:
        return AgentExecution(
            agent=agent,
            model="test/model",
            session_id="test-session",
            elapsed_ms=1.0,
            event_count=3,
            output=output,
        )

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

    def test_validated_agent_outputs_create_only_allowlisted_plans(self) -> None:
        root_intent = _validate_intent(
            {
                "status": "supported",
                "analysisKind": "publication_count_by_year",
                "fromYear": 2021,
                "toYear": 2024,
                "adaptation": None,
            },
            "root",
        )
        root_plan = _validate_root_plan(
            {
                "planType": "root",
                "dimension": "publication_year",
                "metric": "distinct_work_count",
                "chartType": "line",
                "fromYear": 2021,
                "toYear": 2024,
            },
            root_intent,
        )
        self.assertEqual(root_plan.from_year, 2021)
        self.assertEqual(root_plan.to_year, 2024)

        child_intent = _validate_intent(
            {
                "status": "supported",
                "analysisKind": "research_fields",
                "fromYear": None,
                "toYear": None,
                "adaptation": None,
            },
            "child",
        )
        self.assertEqual(
            _validate_child_plan(
                {
                    "planType": "child",
                    "toolId": "research_fields",
                    "chartType": "bar",
                    "limit": 10,
                },
                child_intent,
            ),
            ("research_fields", 10),
        )

    def test_malformed_or_expanded_agent_plan_is_rejected(self) -> None:
        intent = {
            "status": "supported",
            "analysisKind": "author_productivity",
            "fromYear": None,
            "toYear": None,
            "adaptation": None,
        }
        with self.assertRaises(AgentOutputError):
            _validate_child_plan(
                {
                    "planType": "child",
                    "toolId": "raw_sql",
                    "chartType": "bar",
                    "limit": 10,
                },
                intent,
            )

    def test_executor_command_cannot_change_tool_or_parameters(self) -> None:
        _validate_child_execution(
            {
                "executionTool": "author_productivity",
                "parameters": {"limit": 10},
            },
            "author_productivity",
            10,
        )
        with self.assertRaises(AgentOutputError):
            _validate_child_execution(
                {
                    "executionTool": "raw_sql",
                    "parameters": {"limit": 10},
                },
                "author_productivity",
                10,
            )

    def test_evaluator_output_requires_consistent_verdict_shape(self) -> None:
        self.assertEqual(
            _validate_evaluation(
                {
                    "verdict": "pass",
                    "issues": [],
                    "revisionInstruction": None,
                }
            ),
            ("pass", [], None),
        )
        self.assertEqual(
            _validate_evaluation(
                {
                    "verdict": "fail",
                    "issues": ["Requested metric is unsupported"],
                    "revisionInstruction": None,
                }
            ),
            ("fail", ["Requested metric is unsupported"], None),
        )
        with self.assertRaises(AgentOutputError):
            _validate_evaluation(
                {
                    "verdict": "pass",
                    "issues": ["Contradiction"],
                    "revisionInstruction": None,
                }
            )

    def test_planner_schema_failure_gets_one_bounded_repair(self) -> None:
        intent = {
            "status": "supported",
            "analysisKind": "author_productivity",
            "fromYear": None,
            "toYear": None,
            "adaptation": None,
        }
        invalid = self.agent_execution(
            "academic-planner",
            {"planType": "child", "toolId": "raw_sql"},
        )
        valid = self.agent_execution(
            "academic-planner",
            {
                "planType": "child",
                "toolId": "author_productivity",
                "chartType": "bar",
                "limit": 10,
            },
        )
        with patch(
            "backend.agent_service.run_agent",
            side_effect=[invalid, valid],
        ) as mocked_run:
            tool_id, limit, executions = _run_child_planner(
                "most productive authors",
                intent,
            )
        self.assertEqual((tool_id, limit), ("author_productivity", 10))
        self.assertEqual(len(executions), 2)
        self.assertEqual(mocked_run.call_count, 2)

    def test_revision_request_becomes_failure_after_bound_is_reached(self) -> None:
        revise = self.agent_execution(
            "academic-evaluator",
            {
                "verdict": "revise",
                "issues": ["Plan direction is wrong"],
                "revisionInstruction": "Use an available matching direction",
            },
        )
        with patch("backend.agent_service.run_agent", return_value=revise):
            outcome = evaluate_creation(
                prompt="lowest author",
                request_kind="child",
                intent={"analysisKind": "author_productivity"},
                plan={"toolId": "author_productivity"},
                execution_command={"executionTool": "author_productivity"},
                result_summary={"sort": "value_desc"},
                adaptation=None,
                revision_available=False,
            )
        self.assertEqual(outcome.verdict, "fail")
        self.assertIn("bounded revision limit", outcome.issues[-1])

    def test_opencode_json_events_are_parsed_without_accepting_other_text(self) -> None:
        output = "\n".join(
            [
                '{"type":"step_start","sessionID":"session-1"}',
                '{"type":"text","sessionID":"session-1","part":'
                '{"type":"text","text":"{\\\"status\\\":\\\"ok\\\"}"}}',
            ]
        )
        parsed, session_id, event_count = parse_opencode_events(output)
        self.assertEqual(parsed, {"status": "ok"})
        self.assertEqual(session_id, "session-1")
        self.assertEqual(event_count, 2)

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
