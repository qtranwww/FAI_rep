import io
import json
import subprocess
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from mysql.connector import Error as MySQLError

from backend.agent_runtime import (
    AgentRuntimeError,
    StageExecution,
    UnsupportedQuestionError,
    _invoke_stage,
    run_harness,
)
from backend.app import create_app
from backend.analytics_compiler import compile_lineage_query, compile_plan
from backend.canvas_mcp_server import TOOLS, _error, _result
from backend.canonical_plan import PlanValidationError, canonical_plan_from_dict
from backend.artifact_engine import (
    delete_child_artifact,
    filter_children,
    reconcile_metric_evidence,
)
from backend.field_resolver import resolve_operation_values
from backend.harness_engine import (
    execute_draft,
    finalize_run,
    inspect_candidate,
    planning_task,
    save_draft,
    set_chart,
    submit_operations,
    submit_evaluation,
    validate_draft,
)
from backend.harness_store import (
    CoordinationError,
    claim_execution,
    claim_finalization,
    complete_execution,
    create_run,
    fail_execution,
    get_events,
    get_run,
    get_run_summary,
    record_event,
    update_run,
)
from backend.operation_plan import assemble_operations


def annual_plan():
    return {
        "planVersion": 2,
        "scope": {"kind": "works", "artifact_id": None},
        "grain": "group",
        "dimensions": [{"field": "publication_year", "alias": "year"}],
        "measures": [
            {"measure": "work_count", "aggregation": "count_distinct", "alias": "works"}
        ],
        "relationships": [],
        "predicates": [
            {"field": "publication_year", "operator": "between", "value": [2020, 2025]}
        ],
        "having": [],
        "sort": [{"field": "year", "direction": "asc"}],
        "limit": None,
        "population": None,
        "visualization": {
            "chart_type": "line",
            "encodings": {"x": "year", "y": "works"},
            "selection_fields": ["year"],
        },
        "linkedSelection": None,
    }


def annual_operations():
    return {
        "dimensions": [{"field": "publication_year"}],
        "metrics": [
            {"measure": "work_count", "aggregation": "count_distinct"}
        ],
        "filters": [
            {"field": "publication_year", "operator": "between", "value": [2020, 2025]}
        ],
        "sort": [{"by": "publication_year", "direction": "asc"}],
    }


class HarnessTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.store_patch = patch(
            "backend.harness_store.STORE_PATH",
            Path(self.directory.name) / "runs.sqlite3",
        )
        self.store_patch.start()

    def tearDown(self):
        self.store_patch.stop()
        self.directory.cleanup()

    def test_planner_writes_authoritative_shared_state_and_validates(self):
        run_id = create_run(
            "root", "publications per year",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        result = save_draft(run_id, annual_plan(), "planner")
        validation = validate_draft(run_id, "planner")
        self.assertTrue(result["ok"])
        self.assertEqual(get_run(run_id)["status"], "planned")
        self.assertEqual(validation["resultFields"][1]["id"], "works")
        self.assertEqual(
            [event["action"] for event in get_events(run_id)],
            ["run_created", "save_draft", "validate_draft"],
        )

    def test_compact_operations_supply_internal_plan_mechanics(self):
        run_id = create_run(
            "root", "publications per year",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        result = submit_operations(run_id, annual_operations(), "planner")
        draft = get_run(run_id)["draft"]
        self.assertTrue(result["ok"])
        self.assertNotIn("plan", result)
        self.assertEqual(draft["planVersion"], 2)
        self.assertEqual(draft["grain"], "group")
        self.assertEqual(draft["dimensions"][0]["alias"], "publication_year")
        self.assertEqual(draft["visualization"]["chart_type"], "line")
        self.assertEqual(draft["visualization"]["selection_fields"], ["publication_year"])
        self.assertEqual(
            [event["action"] for event in get_events(run_id)],
            ["run_created", "submit_operations"],
        )

    def test_compound_operations_preserve_filter_ranking_and_relationship(self):
        run_id = create_run(
            "root", "top authors by citations in 2022",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        submit_operations(
            run_id,
            {
                "dimensions": [{"field": "author"}],
                "metrics": [
                    {"measure": "citation", "aggregation": "sum", "ref": "citations"}
                ],
                "filters": [
                    {"field": "publication_year", "operator": "eq", "value": 2022},
                    {
                        "field": "authorship.is_fsu_affiliated", "operator": "eq",
                        "value": True,
                    },
                ],
                "having": [{"metric": "citations", "operator": "gt", "value": 0}],
                "sort": [{"by": "citations", "direction": "desc"}],
                "limit": 7,
            },
            "planner",
        )
        draft = get_run(run_id)["draft"]
        self.assertIn("authorship", draft["relationships"])
        self.assertEqual(draft["predicates"][0]["value"], 2022)
        self.assertEqual(draft["predicates"][1]["source"], "relationship")
        self.assertEqual(draft["having"][0]["measure_alias"], "citations")
        self.assertEqual(draft["sort"], [{"field": "citations", "direction": "desc"}])
        self.assertEqual(draft["limit"], 7)

    def test_top_n_author_ranking_does_not_derive_single_author_population(self):
        plan = assemble_operations(
            {
                "dimensions": [{"field": "author"}],
                "metrics": [{"measure": "work_count", "aggregation": "count_distinct"}],
                "filters": [
                    {"field": "authorship.is_fsu_affiliated", "operator": "eq", "value": True}
                ],
                "sort": [{"by": "work_count", "direction": "desc"}],
                "limit": 10,
            },
            scope={"kind": "works", "artifact_id": None},
            linked_selection=None,
            run_kind="root",
        )
        compiled = compile_plan(plan)
        self.assertIsNone(plan.population)
        self.assertNotIn("selected_population", compiled.sql)
        self.assertIn("COUNT(DISTINCT scope.work_id)", compiled.sql)
        self.assertIn("ORDER BY work_count DESC", compiled.sql)
        self.assertIn("LIMIT 10", compiled.sql)

    def test_custom_top_n_is_preserved_for_authors_and_fields(self):
        cases = (
            (
                "author",
                [
                    {
                        "field": "authorship.is_fsu_affiliated",
                        "operator": "eq",
                        "value": True,
                        "question_evidence": "FSU authors",
                    }
                ],
            ),
            ("research_field", []),
        )
        scopes = (
            ("root", {"kind": "works", "artifact_id": None}, None),
            (
                "child",
                {"kind": "root_membership", "artifact_id": "root-1"},
                {"startYear": 2020, "endYear": 2021},
            ),
        )

        for dimension, filters in cases:
            for limit in (1, 2, 4, 7, 8, 13, 50):
                for run_kind, scope, linked_selection in scopes:
                    with self.subTest(
                        dimension=dimension, limit=limit, run_kind=run_kind
                    ):
                        plan = assemble_operations(
                            {
                                "dimensions": [{"field": dimension}],
                                "metrics": [
                                    {
                                        "measure": "work_count",
                                        "aggregation": "count_distinct",
                                    }
                                ],
                                "filters": filters,
                                "sort": [
                                    {"by": "work_count", "direction": "desc"}
                                ],
                                "limit": limit,
                            },
                            scope=scope,
                            linked_selection=linked_selection,
                            run_kind=run_kind,
                        )
                        compiled = compile_plan(plan)

                        self.assertEqual(plan.limit, limit)
                        self.assertIsNone(plan.population)
                        self.assertIn(f"LIMIT {limit}", compiled.sql)
                        self.assertIn("ORDER BY work_count DESC", compiled.sql)
                        if run_kind == "child":
                            self.assertEqual(plan.linked_selection, linked_selection)
                            self.assertIn("scope.artifact_id = %s", compiled.sql)
                            self.assertIn("root-1", compiled.parameters)

    def test_overlapping_author_counts_reconcile_as_pairs_not_unique_works(self):
        plan = assemble_operations(
            {
                "dimensions": [{"field": "author"}],
                "metrics": [{"measure": "work_count", "aggregation": "count_distinct"}],
                "filters": [
                    {"field": "authorship.is_fsu_affiliated", "operator": "eq", "value": True}
                ],
                "sort": [{"by": "work_count", "direction": "desc"}],
                "limit": 8,
            },
            scope={"kind": "works", "artifact_id": None},
            linked_selection=None,
            run_kind="root",
        )
        rows = [
            {"author": "A", "author_label": "Author A", "work_count": 2},
            {"author": "B", "author_label": "Author B", "work_count": 2},
        ]
        evidence = reconcile_metric_evidence(
            plan, rows,
            [("A", "W1"), ("A", "W2"), ("B", "W2"), ("B", "W3")],
        )
        self.assertEqual(evidence["status"], "passed")
        self.assertEqual(evidence["contributingWorkCount"], 3)
        self.assertEqual(evidence["representedPairCount"], 4)
        self.assertEqual(evidence["groupSemantics"], "overlapping_author_work_groups")
        self.assertFalse(evidence["additiveCheck"]["applied"])

        run_id = create_run(
            "root", "top 8 most productive FSU authors",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        update_run(
            run_id, status="executed",
            candidate={
                "rows": rows, "lineage": [], "rowCount": len(rows),
                "metricReconciliation": evidence,
            },
        )
        evidence_ref = inspect_candidate(run_id, "evaluator")["evidenceRef"]
        accepted = submit_evaluation(
            run_id, "accept", [], None, "evaluator", evidence_ref
        )
        self.assertEqual(accepted["decision"], "accept")

    def test_distinct_work_reconciliation_rejects_real_per_mark_mismatch(self):
        plan = assemble_operations(
            {
                "dimensions": [{"field": "author"}],
                "metrics": [{"measure": "work_count", "aggregation": "count_distinct"}],
                "limit": 1,
            },
            scope={"kind": "works", "artifact_id": None},
            linked_selection=None,
            run_kind="root",
        )
        evidence = reconcile_metric_evidence(
            plan,
            [{"author": "A", "author_label": "Author A", "work_count": 3}],
            [("A", "W1"), ("A", "W2")],
        )
        self.assertEqual(evidence["status"], "mismatch")
        self.assertEqual(evidence["representedPairCount"], 2)
        self.assertFalse(evidence["additiveCheck"]["applied"])

        run_id = create_run(
            "root", "top author",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        update_run(
            run_id, status="executed",
            candidate={
                "rows": [], "lineage": [], "rowCount": 0,
                "metricReconciliation": evidence,
            },
        )
        evidence_ref = inspect_candidate(run_id, "evaluator")["evidenceRef"]
        with self.assertRaisesRegex(ValueError, "disagree with lineage"):
            submit_evaluation(
                run_id, "accept", [], None, "evaluator", evidence_ref
            )

    def test_ranked_truncated_result_is_not_treated_as_partition(self):
        plan = assemble_operations(
            {
                "dimensions": [{"field": "research_field"}],
                "metrics": [{"measure": "work_count", "aggregation": "count_distinct"}],
                "sort": [{"by": "work_count", "direction": "desc"}],
                "limit": 1,
            },
            scope={"kind": "works", "artifact_id": None},
            linked_selection=None,
            run_kind="root",
        )
        evidence = reconcile_metric_evidence(
            plan,
            [{"research_field": "F1", "research_field_label": "Field 1", "work_count": 2}],
            [("F1", "W1"), ("F1", "W2")],
        )
        self.assertEqual(evidence["status"], "passed")
        self.assertEqual(evidence["groupSemantics"], "non_partition_or_subset")
        self.assertFalse(evidence["additiveCheck"]["applied"])

    def test_single_ranked_author_population_is_work_level_and_has_lineage(self):
        plan = assemble_operations(
            {
                "dimensions": [
                    {"field": "publication"}, {"field": "publication_year"}
                ],
                "metrics": [{"measure": "citation", "aggregation": "raw"}],
                "derived_population": {
                    "operation": "single_ranked_fsu_author", "direction": "desc"
                },
            },
            scope={"kind": "works", "artifact_id": None},
            linked_selection=None,
            run_kind="root",
        )
        compiled = compile_plan(plan)
        lineage = compile_lineage_query(plan)
        self.assertIsNotNone(plan.population)
        for sql in (compiled.sql, lineage.sql):
            self.assertIn("selected_population", sql)
            self.assertIn("relation.is_fsu_affiliated = TRUE", sql)
            self.assertIn("LIMIT 1", sql)

    def test_single_author_population_cannot_masquerade_as_top_n_ranking(self):
        with self.assertRaisesRegex(ValueError, "cannot rank an author result dimension"):
            assemble_operations(
                {
                    "dimensions": [{"field": "author"}],
                    "metrics": [{"measure": "work_count", "aggregation": "count_distinct"}],
                    "sort": [{"by": "work_count", "direction": "desc"}],
                    "limit": 10,
                    "derived_population": {"operation": "single_ranked_fsu_author"},
                },
                scope={"kind": "works", "artifact_id": None},
                linked_selection=None,
                run_kind="root",
            )

    @patch("backend.field_resolver.read_database_config", return_value=object())
    @patch("backend.field_resolver.connect")
    def test_research_field_name_resolves_and_compiles_as_scope_membership(
        self, connect, _config
    ):
        class Cursor:
            def execute(self, sql, parameters):
                self.sql = sql; self.parameters = parameters
            def fetchall(self):
                return [{"openalex_id": "fields/17", "display_name": "Computer Science"}]
            def close(self): pass

        class Connection:
            def cursor(self, **_kwargs): self.current = Cursor(); return self.current
            def __enter__(self): return self
            def __exit__(self, *_args): pass

        connect.return_value = Connection()
        operations = resolve_operation_values(
            {
                "dimensions": [{"field": "author"}],
                "metrics": [{"measure": "work_count", "aggregation": "count_distinct"}],
                "filters": [
                    {
                        "field": "research_field", "operator": "eq",
                        "value": "Computer Science", "question_evidence": "in Computer Science",
                    },
                    {
                        "field": "authorship.is_fsu_affiliated", "operator": "eq",
                        "value": True, "question_evidence": "FSU authors",
                    },
                ],
                "sort": [{"by": "work_count", "direction": "desc"}],
                "limit": 10,
            }
        )
        plan = assemble_operations(
            operations,
            scope={"kind": "root_membership", "artifact_id": "root-1"},
            linked_selection={"startYear": 2021, "endYear": 2023},
            run_kind="child",
        )
        compiled = compile_plan(plan)
        self.assertEqual(plan.predicates[0].value, "fields/17")
        self.assertIn("scope.artifact_id = %s", compiled.sql)
        self.assertIn("EXISTS (SELECT 1 FROM work_primary_fields", compiled.sql)
        self.assertIn("scope_field.field_id IN (%s)", compiled.sql)
        self.assertIn("root-1", compiled.parameters)
        self.assertIn("fields/17", compiled.parameters)

    @patch("backend.field_resolver.read_database_config", return_value=object())
    @patch("backend.field_resolver.connect")
    def test_research_field_resolution_rejects_unknown_and_ambiguous(
        self, connect, _config
    ):
        class Cursor:
            rows = []
            def execute(self, *_args): pass
            def fetchall(self): return list(self.rows)
            def close(self): pass

        cursor = Cursor()
        class Connection:
            def cursor(self, **_kwargs): return cursor
            def __enter__(self): return self
            def __exit__(self, *_args): pass
        connect.return_value = Connection()
        request = {
            "dimensions": [{"field": "author"}],
            "metrics": [{"measure": "work_count", "aggregation": "count_distinct"}],
            "filters": [{"field": "research_field", "operator": "eq", "value": "Unknown"}],
        }
        with self.assertRaisesRegex(ValueError, "Unknown research field"):
            resolve_operation_values(request)
        cursor.rows = [
            {"openalex_id": "fields/1", "display_name": "Shared"},
            {"openalex_id": "fields/2", "display_name": "Shared"},
        ]
        request["filters"][0]["value"] = "Shared"
        with self.assertRaisesRegex(ValueError, "Ambiguous research field"):
            resolve_operation_values(request)

    def test_replacement_selection_preserves_fixed_research_field_filter(self):
        plan = assemble_operations(
            {
                "dimensions": [{"field": "author"}],
                "metrics": [{"measure": "work_count", "aggregation": "count_distinct"}],
                "filters": [
                    {
                        "field": "research_field", "operator": "eq",
                        "value": "fields/17", "source": "relationship",
                        "question_evidence": "within Computer Science",
                    }
                ],
            },
            scope={"kind": "root_membership", "artifact_id": "root-1"},
            linked_selection={"startYear": 2020, "endYear": 2021},
            run_kind="child",
        )
        replaced = canonical_plan_from_dict(
            {**plan.to_dict(), "linkedSelection": {"startYear": 2024, "endYear": 2025}},
            trusted_scope_id="root-1",
        )
        self.assertEqual(replaced.predicates, plan.predicates)
        self.assertEqual(replaced.linked_selection, {"startYear": 2024, "endYear": 2025})

    def test_selected_scatter_does_not_freeze_linked_years_as_predicate(self):
        operations = {
            "dimensions": [
                {"field": "publication"}, {"field": "publication_year"}
            ],
            "metrics": [{"measure": "citation", "aggregation": "raw"}],
            "chart": "scatter",
        }
        plan = assemble_operations(
            operations,
            scope={"kind": "root_membership", "artifact_id": "root-1"},
            linked_selection={"startYear": 2020, "endYear": 2023},
            run_kind="child",
        )
        self.assertEqual(plan.predicates, ())
        replaced = canonical_plan_from_dict(
            {**plan.to_dict(), "linkedSelection": {"startYear": 2024, "endYear": 2025}},
            trusted_scope_id="root-1",
        )
        compiled = compile_plan(replaced)
        self.assertEqual(replaced.predicates, ())
        self.assertIn(2024, compiled.parameters)
        self.assertIn(2025, compiled.parameters)
        self.assertNotIn(2020, compiled.parameters)
        self.assertNotIn(2023, compiled.parameters)

    def test_explicit_question_year_constraint_survives_replacement_selection(self):
        plan = assemble_operations(
            {
                "dimensions": [
                    {"field": "publication"}, {"field": "publication_year"}
                ],
                "metrics": [{"measure": "citation", "aggregation": "raw"}],
                "filters": [
                    {
                        "field": "publication_year", "operator": "between",
                        "value": [2020, 2023],
                        "question_evidence": "from 2020 through 2023",
                    }
                ],
                "chart": "scatter",
            },
            scope={"kind": "root_membership", "artifact_id": "root-1"},
            linked_selection={"startYear": 2020, "endYear": 2023},
            run_kind="child",
        )
        replaced = canonical_plan_from_dict(
            {**plan.to_dict(), "linkedSelection": {"startYear": 2024, "endYear": 2025}},
            trusted_scope_id="root-1",
        )
        compiled = compile_plan(replaced)
        self.assertEqual(replaced.predicates[0].value, [2020, 2023])
        self.assertEqual(
            replaced.predicates[0].question_evidence, "from 2020 through 2023"
        )
        self.assertEqual(compiled.parameters[-4:], [2020, 2023, 2024, 2025])

    def test_child_filters_require_question_provenance_but_selections_do_not(self):
        base = {
            "dimensions": [
                {"field": "publication"}, {"field": "publication_year"}
            ],
            "metrics": [{"measure": "citation", "aggregation": "raw"}],
            "chart": "scatter",
        }
        for selection in (
            {"minCitations": 1, "maxCitations": 10},
            {"categoryKeys": ["open"]},
            None,
        ):
            plan = assemble_operations(
                base,
                scope={"kind": "root_membership", "artifact_id": "root-1"},
                linked_selection=selection,
                run_kind="child",
            )
            self.assertEqual(plan.predicates, ())
            self.assertEqual(plan.linked_selection, selection)

        with self.assertRaisesRegex(ValueError, "question_evidence"):
            assemble_operations(
                {
                    **base,
                    "filters": [
                        {"field": "cited_by_count", "operator": "gte", "value": 5}
                    ],
                },
                scope={"kind": "root_membership", "artifact_id": "root-1"},
                linked_selection={"minCitations": 5, "maxCitations": 20},
                run_kind="child",
            )

    def test_compact_child_cannot_override_scope_or_selection(self):
        run_id = create_run(
            "child", "publications per year",
            {
                "scope": {"kind": "root_membership", "artifact_id": "root-1"},
                "linkedSelection": {"startYear": 2022, "endYear": 2023},
            },
        )
        operations = annual_operations()
        operations["filters"] = []
        submit_operations(run_id, operations, "planner")
        draft = get_run(run_id)["draft"]
        self.assertEqual(draft["scope"], {"kind": "root_membership", "artifact_id": "root-1"})
        self.assertEqual(draft["linkedSelection"], {"startYear": 2022, "endYear": 2023})
        self.assertEqual(draft["visualization"]["selection_fields"], [])

    def test_percentage_supports_explicit_denominator_semantics(self):
        run_id = create_run(
            "root", "open access proportions",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        submit_operations(
            run_id,
            {
                "dimensions": [{"field": "open_access_status"}],
                "metrics": [
                    {"measure": "open_access_percentage", "aggregation": "percentage"}
                ],
                "chart": "donut",
            },
            "planner",
        )
        compiled = compile_plan(canonical_plan_from_dict(get_run(run_id)["draft"]))
        self.assertIn("OVER ()", compiled.sql)

    def test_invalid_operation_recovery_is_bounded(self):
        run_id = create_run(
            "root", "bad request",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        invalid = {
            "dimensions": [{"field": "publisher"}],
            "metrics": [{"measure": "work_count", "aggregation": "count_distinct"}],
        }
        for _ in range(3):
            with self.assertRaisesRegex(ValueError, "Unsupported dimension"):
                submit_operations(run_id, invalid, "planner")
        with self.assertRaisesRegex(ValueError, "budget exhausted"):
            submit_operations(run_id, annual_operations(), "planner")
        self.assertEqual(get_run(run_id)["status"], "created")

    def test_server_imposes_scope_and_linked_selection(self):
        run_id = create_run(
            "child", "annual works",
            {
                "scope": {"kind": "root_membership", "artifact_id": "root-1"},
                "linkedSelection": {"startYear": 2022, "endYear": 2023},
            },
        )
        malicious = annual_plan()
        malicious["scope"] = {"kind": "works", "artifact_id": None}
        malicious["linkedSelection"] = None
        saved = save_draft(run_id, malicious, "planner")["plan"]
        self.assertEqual(saved["scope"]["kind"], "root_membership")
        self.assertEqual(saved["scope"]["artifact_id"], "root-1")
        self.assertEqual(saved["linkedSelection"], {"startYear": 2022, "endYear": 2023})

    def test_compiler_keeps_composable_operations_parameterized(self):
        plan = annual_plan()
        plan["dimensions"] = [
            {
                "field": "citation_bin", "alias": "citation_range",
                "bin_edges": [0, 1, 11, 51, 101],
            }
        ]
        plan["sort"] = []
        plan["visualization"] = {
            "chart_type": "bar",
            "encodings": {
                "key": "citation_range", "label": "citation_range", "value": "works"
            },
            "selection_fields": ["citation_range"],
        }
        compiled = compile_plan(canonical_plan_from_dict(plan))
        self.assertIn("CASE", compiled.sql)
        self.assertNotIn("2020", compiled.sql)
        self.assertIn(2020, compiled.parameters)
        self.assertIn("101+", compiled.parameters)

    def test_mcp_surface_is_role_specific_and_has_no_arbitrary_sql(self):
        names = {tool["name"] for tool in TOOLS}
        self.assertIn("planner_submit_operations", names)
        self.assertIn("executor_execute", names)
        self.assertIn("orchestrator_finalize", names)
        self.assertNotIn("planner_save_draft", names)
        self.assertNotIn("planner_validate_draft", names)
        self.assertNotIn("run_sql", names)
        by_name = {tool["name"]: tool for tool in TOOLS}
        self.assertIn(
            "evidence_ref",
            by_name["evaluator_submit"]["inputSchema"]["required"],
        )
        self.assertIn(
            "evidence_ref",
            by_name["visualizer_set_chart"]["inputSchema"]["required"],
        )

    def test_executor_is_direct_and_specialists_are_conditional(self):
        config = json.loads(
            (Path(__file__).resolve().parents[2] / "opencode.jsonc").read_text(encoding="utf-8")
        )
        executor = config["agents"]["canvas-executor"]
        allowed = {
            item["action"] for item in executor["permissions"]
            if item["effect"] == "allow"
        }
        self.assertIn("canvas_executor_execute", allowed)
        self.assertIn("ordered stage driver", executor["system"])
        self.assertNotIn("After it succeeds, delegate", executor["system"])

    def test_selected_ask_contract_keeps_server_owned_selection(self):
        config = json.loads(
            (Path(__file__).resolve().parents[2] / "opencode.jsonc").read_text(encoding="utf-8")
        )
        planner = config["agents"]["canvas-planner"]["system"]
        evaluator = config["agents"]["canvas-evaluator"]["system"]
        self.assertIn("authoritative current scope", planner)
        self.assertIn("even when the question does not repeat", planner)
        self.assertIn("effectiveScopeCount may therefore be smaller", evaluator)
        self.assertIn("Never demand that Planner remove", evaluator)

        run_id = create_run(
            "child", "Which 4 research fields have the most publications?",
            {
                "scope": {"kind": "root_membership", "artifact_id": "root-1"},
                "linkedSelection": {"startYear": 2020, "endYear": 2021},
            },
        )
        task = planning_task(run_id)
        self.assertEqual(task["linkedSelection"], {"startYear": 2020, "endYear": 2021})
        self.assertIn("authoritative current scope", task["constraintSemantics"]["linkedSelection"])

    def test_chart_refinement_reuses_unchanged_candidate(self):
        run_id = create_run(
            "root", "annual works",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        save_draft(run_id, annual_plan(), "planner")
        candidate = {
            "rows": [{"year": 2020, "works": 1}], "lineage": [], "rowCount": 1,
        }
        update_run(run_id, status="executed", candidate=candidate)
        evidence_ref = inspect_candidate(run_id, "visualizer")["evidenceRef"]
        set_chart(
            run_id, "bar",
            {"key": "year", "label": "year", "value": "works"},
            ["year"], "visualizer", evidence_ref,
        )
        self.assertEqual(get_run(run_id)["candidate"], candidate)

    def test_chart_only_revision_reuses_candidate_and_clears_stale_evaluation(self):
        run_id = create_run(
            "root", "annual works",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        save_draft(run_id, annual_plan(), "planner")
        candidate = {
            "rows": [{"year": 2020, "works": 1}], "lineage": [], "rowCount": 1,
        }
        update_run(run_id, status="executed", candidate=candidate)
        evaluator_ref = inspect_candidate(run_id, "evaluator")["evidenceRef"]
        submit_evaluation(
            run_id, "revise", ["Use a bar chart"], "Change only the chart",
            "evaluator", evaluator_ref, "chart",
        )
        visualizer_ref = inspect_candidate(run_id, "visualizer")["evidenceRef"]
        set_chart(
            run_id, "bar",
            {"key": "year", "label": "year", "value": "works"},
            ["year"], "visualizer", visualizer_ref,
        )
        revised = get_run(run_id)
        self.assertEqual(revised["status"], "visualized")
        self.assertEqual(revised["candidate"], candidate)
        self.assertIsNone(revised["evaluation"])

    def test_lifecycle_blocks_early_finalization_and_bounds_revision(self):
        run_id = create_run(
            "root", "question",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        with self.assertRaisesRegex(ValueError, "acceptance"):
            finalize_run(run_id, "orchestrator")
        update_run(
            run_id, status="executed", candidate={"rows": [{"x": 1}], "rowCount": 1}
        )
        first_ref = inspect_candidate(run_id, "evaluator")["evidenceRef"]
        first = submit_evaluation(
            run_id, "revise", ["wrong measure"], "change measure",
            "evaluator", first_ref, "analysis",
        )
        self.assertEqual(first["decision"], "revise")
        update_run(run_id, status="executed")
        second_ref = inspect_candidate(run_id, "evaluator")["evidenceRef"]
        second = submit_evaluation(
            run_id, "revise", ["still wrong"], "retry",
            "evaluator", second_ref, "analysis",
        )
        self.assertEqual(second["decision"], "reject")
        self.assertIn("bounded revision", second["issues"][-1])

    @patch("backend.harness_engine.execute_candidate")
    def test_revision_packet_requires_changed_plan_and_evaluates_fresh_candidate(
        self, execute_candidate
    ):
        execute_candidate.return_value = {
            "_rows": [{"publication_year": 2021, "work_count": 5}],
            "_lineage": [("2021", "W1")],
            "resultFields": [
                {"id": "publication_year", "type": "integer", "role": "dimension"},
                {"id": "work_count", "type": "number", "role": "measure"},
            ],
            "rowCount": 1,
            "effectiveScopeCount": 5,
            "rootScopeCount": 5,
            "contributingWorkCount": 1,
            "scopeContained": True,
            "lineageValidated": True,
            "sql": "SELECT parameterized",
            "parameters": [2020, 2025],
            "elapsedMs": 1.5,
        }
        run_id = create_run(
            "root", "annual publications",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        submit_operations(run_id, annual_operations(), "planner")
        execute_draft(run_id, "executor")
        first_plan_ref = get_run(run_id)["candidate"]["planRef"]
        first_evidence = inspect_candidate(run_id, "evaluator")["evidenceRef"]
        submit_evaluation(
            run_id, "revise", ["Year range must begin in 2021"],
            "Change the explicit year filter to 2021-2025", "evaluator",
            first_evidence, "analysis",
        )
        task = planning_task(run_id)
        self.assertEqual(task["revision"]["currentOperations"]["filters"][0]["value"], [2020, 2025])
        self.assertEqual(task["revision"]["candidateSummary"]["planRef"], first_plan_ref)
        self.assertEqual(task["revision"]["issues"], ["Year range must begin in 2021"])
        self.assertIn("2021-2025", task["revision"]["instruction"])
        with self.assertRaisesRegex(ValueError, "revision is a no-op"):
            submit_operations(run_id, annual_operations(), "planner")

        corrected = annual_operations()
        corrected["filters"][0]["value"] = [2021, 2025]
        result = submit_operations(run_id, corrected, "planner")
        self.assertIn("predicates", result["revisionChanges"])
        cleared = get_run(run_id)
        self.assertEqual(cleared["status"], "planned")
        self.assertIsNone(cleared["candidate"])
        self.assertIsNone(cleared["evaluation"])
        execute_draft(run_id, "executor")
        fresh = get_run(run_id)["candidate"]
        self.assertNotEqual(fresh["planRef"], first_plan_ref)
        fresh_evidence = inspect_candidate(run_id, "evaluator")["evidenceRef"]
        accepted = submit_evaluation(
            run_id, "accept", [], None, "evaluator", fresh_evidence
        )
        self.assertEqual(accepted["decision"], "accept")

    def test_rejected_candidate_cannot_finalize_or_create_artifact(self):
        run_id = create_run(
            "root", "question",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        update_run(
            run_id, status="executed", candidate={"rows": [{"x": 1}], "rowCount": 1}
        )
        evidence_ref = inspect_candidate(run_id, "evaluator")["evidenceRef"]
        submit_evaluation(
            run_id, "reject", ["unsupported semantics"], None,
            "evaluator", evidence_ref,
        )
        with self.assertRaisesRegex(ValueError, "acceptance"):
            finalize_run(run_id, "orchestrator")
        self.assertIsNone(get_run(run_id)["artifact"])

    def test_evaluation_requires_current_candidate_evidence(self):
        def executed_run(label):
            run_id = create_run(
                "root", label,
                {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
            )
            update_run(
                run_id, status="executed",
                candidate={"rows": [{"x": 1}], "lineage": [], "rowCount": 1},
            )
            return run_id

        first = executed_run("first")
        second = executed_run("second")
        first_ref = inspect_candidate(first, "evaluator")["evidenceRef"]

        with self.assertRaisesRegex(ValueError, "requires a candidate evidence"):
            submit_evaluation(first, "reject", ["bad"], None, "evaluator", "")
        with self.assertRaisesRegex(CoordinationError, "foreign, or stale"):
            submit_evaluation(
                first, "reject", ["bad"], None, "evaluator", "ev_" + "0" * 32
            )
        with self.assertRaisesRegex(CoordinationError, "foreign, or stale"):
            submit_evaluation(second, "reject", ["bad"], None, "evaluator", first_ref)
        self.assertEqual(get_run_summary(first)["status"], "executed")
        self.assertEqual(get_run_summary(second)["status"], "executed")

        update_run(
            first, status="executed",
            candidate={"rows": [{"x": 2}], "lineage": [], "rowCount": 1},
        )
        with self.assertRaisesRegex(CoordinationError, "foreign, or stale"):
            submit_evaluation(first, "reject", ["stale"], None, "evaluator", first_ref)
        current_ref = inspect_candidate(first, "evaluator")["evidenceRef"]
        accepted = submit_evaluation(
            first, "accept", [], None, "evaluator", current_ref
        )
        self.assertEqual(accepted["candidateId"], get_run(first)["candidate_id"])

    def test_chart_change_invalidates_prior_evidence(self):
        run_id = create_run(
            "root", "annual works",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        save_draft(run_id, annual_plan(), "planner")
        update_run(
            run_id, status="executed",
            candidate={"rows": [{"year": 2020, "works": 1}], "rowCount": 1},
        )
        stale_ref = inspect_candidate(run_id, "evaluator")["evidenceRef"]
        chart_ref = inspect_candidate(run_id, "visualizer")["evidenceRef"]
        set_chart(
            run_id, "bar",
            {"key": "year", "label": "year", "value": "works"},
            ["year"], "visualizer", chart_ref,
        )
        with self.assertRaisesRegex(CoordinationError, "foreign, or stale"):
            submit_evaluation(
                run_id, "reject", ["stale chart"], None, "evaluator", stale_ref
            )
        self.assertEqual(get_run_summary(run_id)["status"], "visualized")
        current_ref = inspect_candidate(run_id, "evaluator")["evidenceRef"]
        submit_evaluation(run_id, "accept", [], None, "evaluator", current_ref)

    @patch("backend.harness_engine.execute_candidate")
    def test_early_inspection_and_stale_rejection_cannot_poison_execution(
        self, execute_candidate
    ):
        execute_candidate.return_value = {
            "_rows": [{"publication": "W1", "publication_year": 2020, "citation": 2}],
            "_lineage": [("W1", "W1")],
            "resultFields": [], "rowCount": 1, "effectiveScopeCount": 1,
            "rootScopeCount": 1, "contributingWorkCount": 1,
            "scopeContained": True, "lineageValidated": True,
            "metricReconciliation": None, "sql": "SELECT", "parameters": [],
            "elapsedMs": 1.0,
        }
        run_id = create_run(
            "root", "scatter",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        submit_operations(run_id, annual_operations(), "planner")
        with self.assertRaises(CoordinationError):
            inspect_candidate(run_id, "evaluator")
        execute_draft(run_id, "executor")
        with self.assertRaises(CoordinationError):
            submit_evaluation(
                run_id, "reject", ["inspection failed"], None,
                "evaluator", "ev_" + "0" * 32,
            )
        self.assertEqual(get_run_summary(run_id)["status"], "executed")
        current_ref = inspect_candidate(run_id, "evaluator")["evidenceRef"]
        submit_evaluation(run_id, "accept", [], None, "evaluator", current_ref)

    @patch("backend.harness_engine.execute_candidate")
    def test_duplicate_execution_is_atomically_blocked(self, execute_candidate):
        entered = threading.Event()
        release = threading.Event()

        def delayed(*_args):
            entered.set()
            self.assertTrue(release.wait(2))
            return {
                "_rows": [{"publication_year": 2020, "work_count": 1}],
                "_lineage": [("2020", "W1")], "resultFields": [],
                "rowCount": 1, "effectiveScopeCount": 1, "rootScopeCount": 1,
                "contributingWorkCount": 1, "scopeContained": True,
                "lineageValidated": True, "metricReconciliation": None,
                "sql": "SELECT", "parameters": [], "elapsedMs": 1.0,
            }

        execute_candidate.side_effect = delayed
        run_id = create_run(
            "root", "annual",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        submit_operations(run_id, annual_operations(), "planner")
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(execute_draft, run_id, "executor-1")
            self.assertTrue(entered.wait(2))
            with self.assertRaisesRegex(CoordinationError, "already in progress"):
                execute_draft(run_id, "executor-2")
            release.set()
            self.assertTrue(first.result()["ok"])
        self.assertEqual(get_run_summary(run_id)["status"], "executed")

    def test_stale_execution_and_duplicate_finalization_claims_are_blocked(self):
        run_id = create_run(
            "root", "annual",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        submit_operations(run_id, annual_operations(), "planner")
        claim = claim_execution(run_id)
        with self.assertRaisesRegex(CoordinationError, "Stale execution"):
            complete_execution(
                run_id, claim["claimToken"], claim["plan_generation"] + 1,
                {"rows": [], "lineage": [], "rowCount": 0}, {},
            )

        accepted_run = create_run(
            "root", "accepted",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        update_run(
            accepted_run, status="executed",
            candidate={"rows": [{"x": 1}], "lineage": [], "rowCount": 1},
        )
        evidence_ref = inspect_candidate(accepted_run, "evaluator")["evidenceRef"]
        submit_evaluation(
            accepted_run, "accept", [], None, "evaluator", evidence_ref
        )
        first_claim = claim_finalization(accepted_run)
        self.assertFalse(first_claim["reused"])
        with self.assertRaisesRegex(CoordinationError, "Finalization requires"):
            claim_finalization(accepted_run)

    def test_execution_claims_are_isolated_between_runs(self):
        run_ids = []
        for label in ("first", "second"):
            run_id = create_run(
                "root", label,
                {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
            )
            submit_operations(run_id, annual_operations(), "planner")
            run_ids.append(run_id)
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(claim_execution, run_ids))
        self.assertEqual({claim["id"] for claim in claims}, set(run_ids))
        self.assertTrue(all(claim["status"] == "executing" for claim in claims))

    def test_stage_driver_never_advances_on_background_acknowledgement(self):
        run_id = create_run(
            "root", "annual",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        acknowledgement = StageExecution(
            "canvas-planner", "background-1", 1.0, 1, ("subagent",), "started"
        )
        with patch("backend.agent_runtime.shutil.which", return_value="opencode"), patch(
            "backend.agent_runtime._invoke_stage", return_value=acknowledgement
        ) as invoke:
            with self.assertRaisesRegex(AgentRuntimeError, "without advancing"):
                run_harness(run_id, database_password="secret")
        self.assertEqual([call.args[1] for call in invoke.call_args_list], ["canvas-planner"])
        self.assertEqual(get_run_summary(run_id)["status"], "created")
        failed = [event for event in get_events(run_id) if event["action"] == "stage_failed"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["detail"]["stageText"], "started")

    def test_stage_driver_reports_unsupported_planner_question(self):
        run_id = create_run(
            "root", "international collaboration",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        unsupported = StageExecution(
            "canvas-planner", "planner-unsupported", 1.0, 1, (),
            "UNSUPPORTED: country or international institution data",
        )
        with patch("backend.agent_runtime.shutil.which", return_value="opencode"), patch(
            "backend.agent_runtime._invoke_stage", return_value=unsupported
        ):
            with self.assertRaisesRegex(
                UnsupportedQuestionError,
                "Not supported yet: country or international institution data",
            ):
                run_harness(run_id, database_password="secret")
        failed = [event for event in get_events(run_id) if event["action"] == "stage_failed"]
        self.assertEqual(len(failed), 1)
        self.assertIn("Not supported yet", failed[0]["detail"]["message"])

    def test_stage_driver_reports_last_failed_planner_submission(self):
        run_id = create_run(
            "root", "invalid plan",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        record_event(
            run_id, "planner", "submit_operations", False,
            {"message": "Unsupported metric"},
        )
        unchanged = StageExecution(
            "canvas-planner", "planner-invalid", 1.0, 1, (), "could not repair"
        )
        with patch("backend.agent_runtime.shutil.which", return_value="opencode"), patch(
            "backend.agent_runtime._invoke_stage", return_value=unchanged
        ):
            with self.assertRaises(AgentRuntimeError) as raised:
                run_harness(run_id, database_password="secret")
        self.assertEqual(
            raised.exception.details["lastSubmitOperationsError"],
            "Unsupported metric",
        )
        self.assertEqual(raised.exception.details["stageText"], "could not repair")

    def test_stage_driver_stops_on_execution_failure(self):
        run_id = create_run(
            "root", "annual",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        submit_operations(run_id, annual_operations(), "planner")
        claim = claim_execution(run_id)
        fail_execution(run_id, claim["claimToken"], "database unavailable")
        with patch("backend.agent_runtime._invoke_stage") as invoke:
            with self.assertRaisesRegex(AgentRuntimeError, "automatic replanning") as raised:
                run_harness(run_id, database_password="secret")
        self.assertEqual(
            raised.exception.details["error"]["message"], "database unavailable"
        )
        invoke.assert_not_called()
        self.assertEqual(get_run_summary(run_id)["status"], "execution_failed")

    @patch("backend.harness_engine.execute_candidate")
    def test_empty_accepted_candidate_does_not_leave_run_finalizing(
        self, execute_candidate
    ):
        execute_candidate.return_value = {
            "_rows": [], "_lineage": [], "resultFields": [],
            "rowCount": 0, "effectiveScopeCount": 0, "rootScopeCount": 0,
            "contributingWorkCount": 0, "scopeContained": True,
            "lineageValidated": True, "metricReconciliation": None,
            "sql": "SELECT", "parameters": [], "elapsedMs": 1.0,
        }
        run_id = create_run(
            "root", "annual",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        submit_operations(run_id, annual_operations(), "planner")
        execute_draft(run_id, "executor")
        evidence_ref = inspect_candidate(run_id, "evaluator")["evidenceRef"]
        submit_evaluation(
            run_id, "accept", [], None, "evaluator", evidence_ref
        )
        with self.assertRaisesRegex(ValueError, "returned no rows"):
            finalize_run(run_id, "stage-driver")
        self.assertEqual(get_run_summary(run_id)["status"], "evaluation_accept")

    @patch("backend.harness_engine.sleep")
    @patch("backend.harness_engine.execute_candidate")
    def test_transient_mysql_execution_error_is_retried(
        self, execute_candidate, sleep
    ):
        evidence = {
            "_rows": [{"publication_year": 2020, "work_count": 1}],
            "_lineage": [("2020", "W1")], "resultFields": [],
            "rowCount": 1, "effectiveScopeCount": 1, "rootScopeCount": 1,
            "contributingWorkCount": 1, "scopeContained": True,
            "lineageValidated": True, "metricReconciliation": None,
            "sql": "SELECT", "parameters": [], "elapsedMs": 1.0,
        }
        execute_candidate.side_effect = [
            MySQLError(msg="connection lost", errno=2013), evidence,
        ]
        run_id = create_run(
            "root", "annual",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        submit_operations(run_id, annual_operations(), "planner")
        execute_draft(run_id, "executor")
        self.assertEqual(get_run_summary(run_id)["status"], "executed")
        self.assertEqual(execute_candidate.call_count, 2)
        sleep.assert_called_once_with(0.5)

    @patch("backend.harness_engine.sleep")
    @patch("backend.harness_engine.execute_candidate")
    def test_non_transient_mysql_execution_error_is_not_retried(
        self, execute_candidate, sleep
    ):
        execute_candidate.side_effect = MySQLError(msg="bad query", errno=1064)
        run_id = create_run(
            "root", "annual",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        submit_operations(run_id, annual_operations(), "planner")
        with self.assertRaises(MySQLError):
            execute_draft(run_id, "executor")
        self.assertEqual(get_run_summary(run_id)["status"], "execution_failed")
        execute_candidate.assert_called_once()
        sleep.assert_not_called()

    @patch("backend.harness_engine.execute_candidate")
    def test_stage_driver_orders_roles_by_authoritative_state(self, execute_candidate):
        execute_candidate.return_value = {
            "_rows": [{"publication_year": 2020, "work_count": 1}],
            "_lineage": [("2020", "W1")], "resultFields": [],
            "rowCount": 1, "effectiveScopeCount": 1, "rootScopeCount": 1,
            "contributingWorkCount": 1, "scopeContained": True,
            "lineageValidated": True, "metricReconciliation": None,
            "sql": "SELECT", "parameters": [], "elapsedMs": 1.0,
        }
        run_id = create_run(
            "root", "annual",
            {"scope": {"kind": "works", "artifact_id": None}, "linkedSelection": None},
        )
        order = []

        def invoke(_executable, agent, current_run, **_kwargs):
            order.append(agent)
            status = get_run_summary(current_run)["status"]
            if agent == "canvas-planner":
                self.assertEqual(status, "created")
                submit_operations(current_run, annual_operations(), "planner")
            elif agent == "canvas-executor":
                self.assertEqual(status, "planned")
                execute_draft(current_run, "executor")
            elif agent == "canvas-evaluator":
                self.assertEqual(status, "executed")
                evidence_ref = inspect_candidate(current_run, "evaluator")["evidenceRef"]
                submit_evaluation(
                    current_run, "accept", [], None, "evaluator", evidence_ref
                )
            return StageExecution(agent, f"session-{agent}", 1.0, 1, (), "ok")

        def finalize(current_run, _actor):
            update_run(
                current_run, status="finalized", artifact={"artifactId": "artifact-1"}
            )
            return {"ok": True, "artifactId": "artifact-1"}

        progress_events = []

        def progress(payload):
            progress_events.append(payload)
            raise RuntimeError("progress callbacks are non-critical")

        with patch("backend.agent_runtime.shutil.which", return_value="opencode"), patch(
            "backend.agent_runtime._invoke_stage", side_effect=invoke
        ), patch("backend.harness_engine.finalize_run", side_effect=finalize):
            result = run_harness(
                run_id, database_password="secret", on_progress=progress
            )
        self.assertEqual(
            order, ["canvas-planner", "canvas-executor", "canvas-evaluator"]
        )
        self.assertEqual(get_run_summary(run_id)["status"], "finalized")
        self.assertEqual(len(result.stages), 3)
        self.assertEqual(
            progress_events,
            [
                {"agent": "canvas-planner", "state": "started"},
                {
                    "agent": "canvas-planner", "state": "completed",
                    "status": "planned", "elapsedMs": 1.0,
                },
                {"agent": "canvas-executor", "state": "started"},
                {
                    "agent": "canvas-executor", "state": "completed",
                    "status": "executed", "elapsedMs": 1.0,
                },
                {"agent": "canvas-evaluator", "state": "started"},
                {
                    "agent": "canvas-evaluator", "state": "completed",
                    "status": "evaluation_accept", "elapsedMs": 1.0,
                },
                {"agent": "stage-driver", "state": "finalizing"},
            ],
        )

    @patch("backend.app._run_and_result")
    @patch("backend.app.start_run", return_value="run-stream")
    def test_root_stream_emits_progress_before_result(self, _start_run, run_result):
        def execute(_run_id, *, on_progress):
            on_progress({"agent": "canvas-planner", "state": "started"})
            on_progress({
                "agent": "canvas-planner", "state": "completed",
                "status": "planned", "elapsedMs": 12.5,
            })
            return {"artifactId": "artifact-stream"}

        run_result.side_effect = execute
        client = create_app().test_client()
        response = client.post(
            "/api/analyses/root/stream", json={"prompt": "annual publications"}
        )
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "text/event-stream")
        self.assertEqual(response.headers["Cache-Control"], "no-cache")
        self.assertEqual(response.headers["X-Accel-Buffering"], "no")
        self.assertLess(body.index("event: progress"), body.index("event: result"))
        self.assertIn('"artifactId":"artifact-stream"', body)

    @patch("backend.app._run_and_result")
    @patch("backend.app.start_run", return_value="run-unsupported")
    def test_root_stream_preserves_unsupported_message(self, _start_run, run_result):
        run_result.side_effect = UnsupportedQuestionError(
            "Not supported yet: country data"
        )
        client = create_app().test_client()
        response = client.post(
            "/api/analyses/root/stream", json={"prompt": "international share"}
        )
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("event: error", body)
        self.assertIn("Not supported yet: country data", body)

    def test_mcp_writer_round_trips_unicode_on_utf8_and_cp1252(self):
        value = {
            "title": "Şule – nghiên cứu",
            "nested": {"rows": [{"name": "İstanbul"}]},
        }

        def capture(encoding, writer):
            buffer = io.BytesIO()
            stream = io.TextIOWrapper(buffer, encoding=encoding, errors="strict")
            with patch("backend.canvas_mcp_server.sys.stdout", stream):
                writer()
                stream.flush()
                raw = buffer.getvalue()
            stream.detach()
            return json.loads(raw.decode(encoding))

        for encoding in ("utf-8", "cp1252"):
            success = capture(encoding, lambda: _result(1, value))
            self.assertEqual(success["result"]["structuredContent"], value)
            self.assertEqual(
                json.loads(success["result"]["content"][0]["text"]), value
            )
            failure = capture(encoding, lambda: _error(2, ValueError("Başlık Ş")))
            self.assertEqual(
                failure["result"]["structuredContent"]["message"], "Başlık Ş"
            )

    @patch("backend.artifact_engine.read_database_config", return_value=object())
    @patch("backend.artifact_engine.root_context")
    @patch("backend.artifact_engine.connect")
    def test_filtering_no_children_is_agent_free(self, connect, root_context, _config):
        root_context.return_value = {
            "linkedSelection": {"startYear": 2020, "endYear": 2025},
            "datasetAvailability": {"work_count": 10},
        }

        class Cursor:
            def execute(self, *_args): pass
            def fetchall(self): return []
            def close(self): pass

        class Connection:
            def cursor(self, **_kwargs): return Cursor()
            def commit(self): pass
            def __enter__(self): return self
            def __exit__(self, *_args): pass

        connect.return_value = Connection()
        result = filter_children("root-1", {"startYear": 2020, "endYear": 2025})
        self.assertEqual(result["children"], [])
        self.assertEqual(result["diagnostics"]["agentDelegations"], 0)
        self.assertEqual(result["diagnostics"]["toolCallCount"], 0)

    @patch("backend.artifact_engine.read_database_config", return_value=object())
    @patch("backend.artifact_engine.connect")
    def test_delete_child_removes_membership_and_keeps_numbering_tombstone(
        self, connect, _config
    ):
        statements = []

        class Cursor:
            def execute(self, sql, parameters):
                statements.append((" ".join(sql.split()), parameters))

            def fetchone(self):
                return {
                    "node_id": "BM2",
                    "kind": "child",
                    "plan_json": {"canonicalPlan": {"planVersion": 2}},
                }

            def close(self): pass

        class Connection:
            committed = False
            def cursor(self, **_kwargs): return Cursor()
            def commit(self): self.committed = True
            def __enter__(self): return self
            def __exit__(self, *_args): pass

        connection = Connection()
        connect.return_value = connection
        result = delete_child_artifact("artifact-2")
        self.assertEqual(result["nodeId"], "BM2")
        self.assertTrue(result["deleted"])
        self.assertTrue(connection.committed)
        self.assertTrue(any(
            statement.startswith("DELETE FROM artifact_mark_membership")
            for statement, _ in statements
        ))
        update = next(
            parameters for statement, parameters in statements
            if statement.startswith("UPDATE analysis_artifacts")
        )
        self.assertIn("deletedAt", json.loads(update[0]))

    @patch("backend.artifact_engine.execute_candidate")
    @patch("backend.artifact_engine.read_database_config", return_value=object())
    @patch("backend.artifact_engine.root_context")
    @patch("backend.artifact_engine.connect")
    def test_filtering_skips_deleted_child(
        self, connect, root_context, _config, execute_candidate
    ):
        root_context.return_value = {
            "linkedSelection": {"startYear": 2021, "endYear": 2022},
            "datasetAvailability": {"work_count": 10},
        }

        class Cursor:
            def execute(self, *_args): pass
            def fetchall(self):
                return [{
                    "id": "artifact-2",
                    "node_id": "BM2",
                    "plan_json": {"deletedAt": "2026-12-20T00:00:00+00:00"},
                }]
            def close(self): pass

        class Connection:
            def cursor(self, **_kwargs): return Cursor()
            def commit(self): pass
            def __enter__(self): return self
            def __exit__(self, *_args): pass

        connect.return_value = Connection()
        result = filter_children(
            "root-1", {"startYear": 2021, "endYear": 2022}
        )
        self.assertEqual(result["children"], [])
        self.assertEqual(result["diagnostics"]["childCount"], 0)
        execute_candidate.assert_not_called()

    def test_growth_selection_keeps_hidden_baseline_year(self):
        payload = annual_plan()
        payload["measures"] = [
            {
                "measure": "publication_growth",
                "aggregation": "growth",
                "alias": "growth",
            }
        ]
        payload["visualization"]["encodings"]["y"] = "growth"
        payload["linkedSelection"] = {"startYear": 2022, "endYear": 2023}
        compiled = compile_plan(canonical_plan_from_dict(payload))
        normalized_sql = " ".join(compiled.sql.split())
        self.assertIn("LAG(work_count)", normalized_sql)
        self.assertIn("SELECT * FROM computed WHERE year >= %s", normalized_sql)
        self.assertEqual(compiled.parameters[-3:], [2021, 2023, 2022])

    @patch("backend.artifact_engine.execute_candidate")
    @patch("backend.artifact_engine.canonical_plan_from_dict")
    @patch("backend.artifact_engine.read_database_config", return_value=object())
    @patch("backend.artifact_engine.root_context")
    @patch("backend.artifact_engine.connect")
    def test_filtering_blocks_metric_mismatch_before_mutation(
        self, connect, root_context, _config, build_plan, execute_candidate
    ):
        root_context.return_value = {
            "linkedSelection": {"startYear": 2022, "endYear": 2023},
            "datasetAvailability": {"work_count": 10},
        }
        build_plan.return_value = object()
        execute_candidate.return_value = {
            "metricReconciliation": {"status": "mismatch"}
        }
        statements = []

        class Cursor:
            def execute(self, sql, parameters):
                statements.append((" ".join(sql.split()), parameters))
            def fetchall(self):
                return [{
                    "id": "artifact-2", "node_id": "BM2",
                    "plan_json": {"canonicalPlan": {"planVersion": 2}},
                }]
            def close(self): pass

        class Connection:
            committed = False
            def cursor(self, **_kwargs): return Cursor()
            def commit(self): self.committed = True
            def __enter__(self): return self
            def __exit__(self, *_args): pass

        connection = Connection()
        connect.return_value = connection
        with self.assertRaisesRegex(ValueError, "mismatched metrics for BM2"):
            filter_children("root-1", {"startYear": 2022, "endYear": 2023})
        self.assertFalse(connection.committed)
        self.assertFalse(any(
            statement.startswith("DELETE FROM artifact_mark_membership")
            for statement, _ in statements
        ))

    @patch("backend.artifact_engine.result_contract", return_value={"rows": []})
    @patch("backend.artifact_engine.compatibility_data", return_value=[])
    @patch(
        "backend.artifact_engine.describe_plan",
        return_value={"title": "Annual", "description": "Filtered"},
    )
    @patch("backend.artifact_engine.insert_lineage", return_value=1)
    @patch("backend.artifact_engine.execute_candidate")
    @patch("backend.artifact_engine.canonical_plan_from_dict")
    @patch("backend.artifact_engine.read_database_config", return_value=object())
    @patch("backend.artifact_engine.root_context")
    @patch("backend.artifact_engine.connect")
    def test_filtering_skips_invalid_child_and_updates_others(
        self, connect, root_context, _config, build_plan, execute_candidate,
        _insert_lineage, _describe_plan, _compatibility_data, _result_contract,
    ):
        root_context.return_value = {
            "linkedSelection": {"startYear": 2022, "endYear": 2023},
            "datasetAvailability": {"work_count": 10},
        }

        class Plan:
            def to_dict(self): return {"planVersion": 2}

        plan = Plan()
        build_plan.side_effect = [PlanValidationError("empty year range"), plan]
        execute_candidate.return_value = {
            "_lineage": [], "_rows": [], "_compiled": object(),
            "rootScopeCount": 10, "effectiveScopeCount": 2,
            "metricReconciliation": {"status": "passed"},
            "sql": "SELECT", "parameters": [],
        }
        statements = []

        class Cursor:
            def execute(self, sql, parameters):
                statements.append((" ".join(sql.split()), parameters))
            def fetchall(self):
                return [
                    {
                        "id": "artifact-2", "node_id": "BM2",
                        "plan_json": {"canonicalPlan": {"planVersion": 2}},
                    },
                    {
                        "id": "artifact-3", "node_id": "BM3",
                        "plan_json": {"canonicalPlan": {"planVersion": 2}},
                    },
                ]
            def close(self): pass

        class Connection:
            committed = False
            def cursor(self, **_kwargs): return Cursor()
            def commit(self): self.committed = True
            def __enter__(self): return self
            def __exit__(self, *_args): pass

        connection = Connection()
        connect.return_value = connection
        result = filter_children(
            "root-1", {"startYear": 2022, "endYear": 2023}
        )
        self.assertEqual([child["nodeId"] for child in result["skipped"]], ["BM2"])
        self.assertEqual([child["nodeId"] for child in result["children"]], ["BM3"])
        self.assertNotIn("message", result)
        self.assertTrue(connection.committed)
        deletes = [
            parameters for statement, parameters in statements
            if statement.startswith("DELETE FROM artifact_mark_membership")
        ]
        self.assertEqual(deletes, [["artifact-3"]])

    @patch("backend.agent_runtime.shutil.which", return_value="opencode")
    @patch("backend.agent_runtime.subprocess.run")
    def test_runtime_uses_stdin_and_state_not_agent_json(self, run, _which):
        run.return_value = subprocess.CompletedProcess(
            [], 0,
            stdout="\n".join(
                [
                    json.dumps({"type": "tool_use", "sessionID": "s1", "part": {"tool": "subagent"}}),
                    json.dumps({"type": "text", "sessionID": "s1", "part": {"type": "text", "text": "finalized"}}),
                ]
            ),
            stderr="",
        )
        result = _invoke_stage(
            "opencode", "canvas-planner", "run-1", database_password="secret"
        )
        self.assertEqual(run.call_args.kwargs["input"], "run_id: run-1")
        self.assertEqual(run.call_args.kwargs["env"]["MYSQL_PASSWORD"], "secret")
        self.assertEqual(result.tool_calls, ("subagent",))
        self.assertEqual(result.text, "finalized")


if __name__ == "__main__":
    unittest.main()
