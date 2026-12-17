import unittest
from unittest.mock import patch

from backend.analysis_service import (
    citation_bounds,
    normalize_selection,
    proportion_data,
    replace_linked_selection,
    selection_bounds,
    validate_root_linked_selection,
    validate_root_selection,
)
from backend.agent_runtime import (
    AgentExecution,
    AgentOutputError,
    parse_opencode_events,
)
from backend.agent_service import (
    _run_child_planner,
    _run_intent,
    _validate_child_execution,
    _validate_evaluation,
    _validate_child_plan,
    _validate_intent,
    _validate_root_plan,
    evaluate_creation,
)
from backend.prepare_analysis_data import is_fsu_affiliated
from backend.query_builder import (
    CategoryRootPlan,
    ChildAnalysisPlan,
    PublicationCountPlan,
    ProportionRootPlan,
    ScatterRootPlan,
    build_category_root_query,
    build_child_analysis_query,
    build_publication_count_query,
    build_proportion_root_query,
    build_scatter_root_query,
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

    def test_category_root_query_has_top_n_and_canonical_keys(self) -> None:
        sql, parameters = build_category_root_query(
            CategoryRootPlan(limit=3)
        )

        self.assertIn("field.openalex_id AS category_key", sql)
        self.assertIn("COUNT(DISTINCT work.openalex_id)", sql)
        self.assertIn("ORDER BY value DESC, label ASC", sql)
        self.assertIn("LIMIT 3", sql)
        self.assertEqual(parameters, [2020, 2025])

    def test_scatter_root_query_returns_one_row_per_work(self) -> None:
        sql, parameters = build_scatter_root_query(
            ScatterRootPlan(from_year=2021, to_year=2024)
        )

        self.assertIn("openalex_id AS work_key", sql)
        self.assertIn("publication_year", sql)
        self.assertIn("cited_by_count", sql)
        self.assertNotIn("GROUP BY", sql)
        self.assertEqual(parameters, [2021, 2024])

    def test_open_access_root_is_an_exclusive_partition(self) -> None:
        sql, parameters = build_proportion_root_query(ProportionRootPlan())

        self.assertIn("WHEN is_open_access = TRUE THEN 'open'", sql)
        self.assertIn("WHEN is_open_access = FALSE THEN 'closed'", sql)
        self.assertIn("ELSE 'unknown'", sql)
        self.assertIn("COUNT(DISTINCT openalex_id)", sql)
        self.assertEqual(parameters, [2020, 2025])

        data = proportion_data(
            [
                {"category_key": "open", "label": "Open access", "value": 3},
                {"category_key": "closed", "label": "Closed access", "value": 1},
            ]
        )
        self.assertEqual(sum(item["value"] for item in data), 4)
        self.assertEqual(sum(item["percentage"] for item in data), 100)

    def test_open_access_child_respects_root_mark_selection(self) -> None:
        sql, parameters = build_child_analysis_query(
            ChildAnalysisPlan(
                tool_id="open_access_breakdown",
                root_artifact_id="root-id",
                category_keys=("open", "unknown"),
                limit=None,
            )
        )

        self.assertIn("scope.mark_key IN (%s, %s)", sql)
        self.assertIn("COUNT(DISTINCT scope.work_id)", sql)
        self.assertIn("work.is_open_access", sql)
        self.assertNotIn("LIMIT", sql)
        self.assertEqual(parameters, ["root-id", "open", "unknown"])

    def test_line_child_groups_selected_root_works_by_year(self) -> None:
        sql, parameters = build_child_analysis_query(
            ChildAnalysisPlan(
                tool_id="publication_count_by_year",
                root_artifact_id="root-id",
                category_keys=("open",),
                limit=None,
            )
        )

        self.assertIn("work.publication_year AS year", sql)
        self.assertIn("COUNT(DISTINCT scope.work_id)", sql)
        self.assertIn("scope.mark_key IN (%s)", sql)
        self.assertEqual(parameters, ["root-id", "open"])

    def test_scatter_selection_requires_both_axes_and_valid_boundaries(self) -> None:
        root_plan = {
            "chartType": "scatter",
            "fixedPredicates": [
                {
                    "value": {"startYear": 2020, "endYear": 2025},
                }
            ],
        }
        selection = normalize_selection(
            {
                "startYear": 2022,
                "endYear": 2022,
                "minCitations": 0,
                "maxCitations": 0,
            },
            required=True,
        )

        self.assertEqual(citation_bounds(selection), (0, 0))
        validate_root_linked_selection(root_plan, selection)
        with self.assertRaises(ValueError):
            validate_root_linked_selection(
                root_plan,
                normalize_selection(
                    {"startYear": 2022, "endYear": 2023},
                    required=True,
                ),
            )
        with self.assertRaises(ValueError):
            normalize_selection(
                {
                    "startYear": 2022,
                    "endYear": 2023,
                    "minCitations": 5,
                    "maxCitations": 4,
                },
                required=True,
            )

    def test_scatter_child_applies_both_predicates_to_the_same_work(self) -> None:
        sql, parameters = build_child_analysis_query(
            ChildAnalysisPlan(
                tool_id="citation_scatter",
                root_artifact_id="root-id",
                from_year=2021,
                to_year=2023,
                min_citations=4,
                max_citations=12,
                limit=None,
            )
        )

        self.assertIn("work.publication_year BETWEEN %s AND %s", sql)
        self.assertIn("work.cited_by_count BETWEEN %s AND %s", sql)
        self.assertIn("work.openalex_id AS work_key", sql)
        self.assertNotIn("LIMIT", sql)
        self.assertEqual(parameters, ["root-id", 2021, 2023, 4, 12])

    def test_category_selection_is_validated_against_root_domain(self) -> None:
        root_plan = {
            "chartType": "bar",
            "categoryDomain": [
                {"key": "F1", "label": "Field 1"},
                {"key": "F2", "label": "Field 2"},
            ],
        }
        selection = normalize_selection({"categoryKeys": ["F2", "F1", "F2"]})
        self.assertEqual(selection, {"categoryKeys": ["F2", "F1"]})
        validate_root_linked_selection(root_plan, selection)
        with self.assertRaises(ValueError):
            validate_root_linked_selection(
                root_plan,
                {"categoryKeys": ["outside"]},
            )

    def test_child_query_filters_category_marks_not_aggregate_values(self) -> None:
        sql, parameters = build_child_analysis_query(
            ChildAnalysisPlan(
                tool_id="author_productivity",
                root_artifact_id="root-id",
                category_keys=("F1", "F2"),
                limit=3,
            )
        )

        self.assertIn("scope.mark_key IN (%s, %s)", sql)
        self.assertNotIn("value BETWEEN", sql)
        self.assertEqual(parameters, ["root-id", "F1", "F2"])

    def test_citation_child_ranks_works_inside_root_scope(self) -> None:
        sql, parameters = build_child_analysis_query(
            ChildAnalysisPlan(
                tool_id="citation_impact",
                root_artifact_id="root-id",
                category_keys=("F1",),
                limit=5,
            )
        )

        self.assertIn("work.cited_by_count AS value", sql)
        self.assertIn("scope.mark_key IN (%s)", sql)
        self.assertIn("ORDER BY value DESC", sql)
        self.assertEqual(parameters, ["root-id", "F1"])

    def test_validated_agent_outputs_create_only_allowlisted_plans(self) -> None:
        root_intent = _validate_intent(
            {
                "status": "supported",
                "analysisKind": "publication_count_by_year",
                "fromYear": 2021,
                "toYear": 2024,
                "limit": None,
                "adaptation": None,
            },
            "root",
        )
        root_plan = _validate_root_plan(
            {
                "planType": "root",
                "toolId": "publication_count_by_year",
                "dimension": "publication_year",
                "metric": "distinct_work_count",
                "chartType": "line",
                "fromYear": 2021,
                "toYear": 2024,
                "limit": None,
            },
            root_intent,
        )
        self.assertEqual(root_plan.from_year, 2021)
        self.assertEqual(root_plan.to_year, 2024)

        category_intent = _validate_intent(
            {
                "status": "supported",
                "analysisKind": "research_fields",
                "fromYear": 2020,
                "toYear": 2025,
                "limit": 3,
                "adaptation": None,
            },
            "root",
        )
        category_plan = _validate_root_plan(
            {
                "planType": "root",
                "toolId": "research_fields",
                "dimension": "research_field",
                "metric": "distinct_work_count",
                "chartType": "bar",
                "fromYear": 2020,
                "toYear": 2025,
                "limit": 3,
            },
            category_intent,
        )
        self.assertIsInstance(category_plan, CategoryRootPlan)
        self.assertEqual(category_plan.limit, 3)

        scatter_intent = _validate_intent(
            {
                "status": "supported",
                "analysisKind": "citation_scatter",
                "fromYear": 2020,
                "toYear": 2025,
                "limit": None,
                "adaptation": None,
            },
            "root",
        )
        scatter_plan = _validate_root_plan(
            {
                "planType": "root",
                "toolId": "citation_scatter",
                "xDimension": "publication_year",
                "yDimension": "cited_by_count",
                "grain": "work",
                "chartType": "scatter",
                "fromYear": 2020,
                "toYear": 2025,
                "limit": None,
            },
            scatter_intent,
        )
        self.assertIsInstance(scatter_plan, ScatterRootPlan)

        proportion_intent = _validate_intent(
            {
                "status": "supported",
                "analysisKind": "open_access_breakdown",
                "fromYear": 2020,
                "toYear": 2025,
                "limit": None,
                "adaptation": None,
            },
            "root",
        )
        proportion_plan = _validate_root_plan(
            {
                "planType": "root",
                "toolId": "open_access_breakdown",
                "dimension": "open_access_status",
                "metric": "distinct_work_count",
                "chartType": "donut",
                "fromYear": 2020,
                "toYear": 2025,
                "limit": None,
            },
            proportion_intent,
        )
        self.assertIsInstance(proportion_plan, ProportionRootPlan)

        child_intent = _validate_intent(
            {
                "status": "supported",
                "analysisKind": "research_fields",
                "fromYear": None,
                "toYear": None,
                "limit": 10,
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

        scatter_child_intent = _validate_intent(
            {
                "status": "supported",
                "analysisKind": "citation_scatter",
                "fromYear": None,
                "toYear": None,
                "limit": None,
                "adaptation": None,
            },
            "child",
        )
        self.assertEqual(
            _validate_child_plan(
                {
                    "planType": "child",
                    "toolId": "citation_scatter",
                    "chartType": "scatter",
                    "limit": None,
                },
                scatter_child_intent,
            ),
            ("citation_scatter", None),
        )

        proportion_child_intent = _validate_intent(
            {
                "status": "supported",
                "analysisKind": "open_access_breakdown",
                "fromYear": None,
                "toYear": None,
                "limit": None,
                "adaptation": None,
            },
            "child",
        )
        self.assertEqual(
            _validate_child_plan(
                {
                    "planType": "child",
                    "toolId": "open_access_breakdown",
                    "chartType": "donut",
                    "limit": None,
                },
                proportion_child_intent,
            ),
            ("open_access_breakdown", None),
        )

        line_child_intent = _validate_intent(
            {
                "status": "supported",
                "analysisKind": "publication_count_by_year",
                "fromYear": None,
                "toYear": None,
                "limit": None,
                "adaptation": None,
            },
            "child",
        )
        self.assertEqual(
            _validate_child_plan(
                {
                    "planType": "child",
                    "toolId": "publication_count_by_year",
                    "chartType": "line",
                    "limit": None,
                },
                line_child_intent,
            ),
            ("publication_count_by_year", None),
        )

    def test_malformed_or_expanded_agent_plan_is_rejected(self) -> None:
        intent = {
            "status": "supported",
            "analysisKind": "author_productivity",
            "fromYear": None,
            "toYear": None,
            "limit": 10,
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

    def test_no_adaptation_sentinel_is_normalized_to_null(self) -> None:
        intent = _validate_intent(
            {
                "status": "supported",
                "analysisKind": "citation_scatter",
                "fromYear": 2020,
                "toYear": 2025,
                "limit": None,
                "adaptation": "none",
            },
            "root",
        )

        self.assertIsNone(intent["adaptation"])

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
        _validate_child_execution(
            {"executionTool": "citation_scatter", "parameters": {}},
            "citation_scatter",
            None,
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

    def test_evaluator_normalizes_safe_issue_variants(self) -> None:
        self.assertEqual(
            _validate_evaluation(
                {
                    "verdict": "pass",
                    "issues": "none",
                    "revisionInstruction": None,
                }
            ),
            ("pass", [], None),
        )
        self.assertEqual(
            _validate_evaluation(
                {
                    "verdict": "fail",
                    "issues": "Unsupported metric",
                    "revisionInstruction": None,
                }
            ),
            ("fail", ["Unsupported metric"], None),
        )
        with self.assertRaises(AgentOutputError):
            _validate_evaluation(
                {
                    "verdict": "pass",
                    "issues": {"message": "none"},
                    "revisionInstruction": None,
                }
            )

    def test_planner_schema_failure_gets_one_bounded_repair(self) -> None:
        intent = {
            "status": "supported",
            "analysisKind": "author_productivity",
            "fromYear": None,
            "toYear": None,
            "limit": 10,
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

    def test_intent_schema_failure_gets_one_bounded_repair(self) -> None:
        invalid = self.agent_execution(
            "academic-intent",
            {
                "status": "ok",
                "analysisKind": "research_fields",
                "fromYear": 2020,
                "toYear": 2025,
                "limit": 3,
                "adaptation": None,
            },
        )
        valid = self.agent_execution(
            "academic-intent",
            {
                "status": "supported",
                "analysisKind": "research_fields",
                "fromYear": 2020,
                "toYear": 2025,
                "limit": 3,
                "adaptation": None,
            },
        )
        with patch(
            "backend.agent_service.run_agent",
            side_effect=[invalid, valid],
        ) as mocked_run:
            intent, executions = _run_intent(
                "root",
                "top three research fields",
            )
        self.assertEqual(intent["limit"], 3)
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
