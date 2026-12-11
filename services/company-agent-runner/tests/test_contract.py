import importlib.util
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("company_agent_runner", HERE / "app.py")
RUNNER = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(RUNNER)


class CompanyAgentRunnerTests(unittest.TestCase):
    def test_path_scope_blocks_traversal(self):
        self.assertTrue(RUNNER.path_is_allowed("src/pricing.py", ["src/**"]))
        self.assertFalse(RUNNER.path_is_allowed("../secrets.env", ["**"]))
        self.assertFalse(RUNNER.path_is_allowed("src\\..\\secret.env", ["src/**"]))

    def test_repository_scope_is_explicit(self):
        import os
        os.environ["TRUSTED_REPOSITORY"] = "Noetfield-Systems/TrustField-Technologies"
        self.assertEqual(RUNNER.configured_repository(), "Noetfield-Systems/TrustField-Technologies")

    def test_issue_binding_maps_exact_specialist(self):
        contract = {
            "issue_bindings": [{"issue": 196, "agent_id": "TF-AGENT-01"}],
            "agents": [{"agent_id": "TF-AGENT-01", "allowed_paths": ["workers/**"]}]
        }
        agent = RUNNER.resolve_agent(contract, 196, "TF-AGENT-01")
        self.assertEqual(agent["agent_id"], "TF-AGENT-01")
        with self.assertRaises(Exception):
            RUNNER.resolve_agent(contract, 196, "TF-AGENT-02")


if __name__ == "__main__":
    unittest.main()
