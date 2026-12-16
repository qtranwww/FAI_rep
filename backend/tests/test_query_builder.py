import unittest

from backend.prompt_adapter import adapt_root_prompt
from backend.query_builder import (
    PublicationCountPlan,
    build_publication_count_query,
)


class QueryBuilderTest(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
