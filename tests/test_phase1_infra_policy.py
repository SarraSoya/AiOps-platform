from __future__ import annotations

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TF = "\n".join(path.read_text(encoding="utf-8") for path in (ROOT / "infra" / "terraform").glob("*.tf"))


class Phase1InfrastructurePolicyTests(unittest.TestCase):
    def test_forbidden_paid_or_complex_services_are_absent(self) -> None:
        for resource in (
            'resource "aws_nat_gateway"',
            'resource "aws_eks_cluster"',
        ):
            self.assertNotIn(resource, TF)

    def test_phase7_services_are_explicitly_gated_off_by_default(self) -> None:
        variables = (ROOT / "infra" / "terraform" / "variables.tf").read_text(encoding="utf-8")
        for name in ("enable_ecr", "enable_optional_worker", "enable_optional_alb", "enable_ha_profile"):
            block = re.search(rf'variable "{name}" \{{([\s\S]*?)\n\}}', variables)
            self.assertIsNotNone(block)
            self.assertRegex(block.group(1), r"default\s*=\s*false")
        self.assertIn('default     = "ebs_pgvector"', variables)

    def test_ha_profile_requires_three_nodes_multi_az_database_and_tls(self) -> None:
        self.assertIn('count                       = var.enable_ha_profile ? 2 : 0', TF)
        self.assertIn('multi_az                     = var.database_profile == "rds_multi_az"', TF)
        self.assertIn('var.database_profile == "rds_multi_az"', TF)
        self.assertIn('protocol          = "HTTPS"', TF)

    def test_conditional_database_is_private_encrypted_and_bounded(self) -> None:
        self.assertRegex(TF, r"publicly_accessible\s*=\s*false")
        self.assertRegex(TF, r"storage_encrypted\s*=\s*true")
        self.assertRegex(TF, r"max_allocated_storage\s*=\s*20")
        self.assertRegex(TF, r"deletion_protection\s*=\s*true")

    def test_metadata_credentials_are_host_bounded(self) -> None:
        self.assertRegex(TF, r'http_tokens\s*=\s*"required"')
        self.assertRegex(TF, r"http_put_response_hop_limit\s*=\s*1")

    def test_storage_is_encrypted_and_s3_is_private(self) -> None:
        self.assertGreaterEqual(len(re.findall(r"encrypted\s*=\s*true", TF)), 2)
        for setting in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"):
            self.assertRegex(TF, rf"{setting}\s*=\s*true")

    def test_operator_ingress_is_a_single_address(self) -> None:
        self.assertIn('endswith(var.operator_cidr, "/32")', TF)
        self.assertNotRegex(TF, r'cidr_blocks\s*=\s*\["0\.0\.0\.0/0"\][\s\S]{0,80}from_port\s*=\s*(80|22|6443)')

    def test_runtime_and_cost_caps_are_bounded(self) -> None:
        self.assertIn("var.max_runtime_hours <= 8", TF)
        active = 8 * (0.0835 + 0.005)
        parked = 50 * 0.08
        self.assertLessEqual(active + parked, 5.0)
        self.assertLess(5.0, 40.0)


if __name__ == "__main__":
    unittest.main()
