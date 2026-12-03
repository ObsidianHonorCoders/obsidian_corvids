import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from deploy.check_compose import main, validate_config

IMAGE = "example/service@sha256:" + "a" * 64


def service(networks=(), **overrides):
    value = {
        "image": IMAGE,
        "networks": {network: {} for network in networks},
        "logging": {"driver": "json-file", "options": {"max-size": "10m", "max-file": "3"}},
    }
    value.update(overrides)
    return value


def valid_config():
    return {
        "networks": {
            "backend": {"internal": True},
            "ingress": {"internal": True},
            "proxy": {"internal": True},
            "egress": {"internal": False},
            "model-egress": {"internal": False},
        },
        "services": {
            "app": service(
                ("backend", "ingress", "proxy"),
                build={"args": {"PYTHON_BASE_IMAGE": IMAGE}},
                environment={"CF_ACCESS_TEAM": "acme-prod", "CF_ACCESS_AUD": "acme-prod-audience"},
                read_only=True,
                cap_drop=["ALL"],
                security_opt=["no-new-privileges:true"],
            ),
            "ollama": service(("backend", "model-egress")),
            "model-init": service(("backend",)),
            "egress-proxy": service(
                ("proxy", "egress"),
                read_only=True,
                cap_drop=["ALL"],
                security_opt=["no-new-privileges:true"],
            ),
            "cloudflared": service(
                ("ingress", "egress"),
                read_only=True,
                cap_drop=["ALL"],
                security_opt=["no-new-privileges:true"],
            ),
        }
    }


class DeploymentPolicyTests(unittest.TestCase):
    def test_accepts_hardened_digest_pinned_topology(self):
        validate_config(valid_config())

    def test_rejects_mutable_image_reference(self):
        config = valid_config()
        config["services"]["ollama"]["image"] = "ollama/ollama:latest"
        with self.assertRaisesRegex(ValueError, "digest"):
            validate_config(config)

    def test_rejects_ci_placeholder_image_digest(self):
        config = valid_config()
        config["services"]["ollama"]["image"] = "ollama/ollama@sha256:" + "0" * 64
        with self.assertRaisesRegex(ValueError, "verified"):
            validate_config(config)

    def test_rejects_example_access_configuration(self):
        config = valid_config()
        config["services"]["app"]["environment"] = {
            "CF_ACCESS_TEAM": "your-team-name",
            "CF_ACCESS_AUD": "your-access-application-audience",
        }
        with self.assertRaisesRegex(ValueError, "team slug"):
            validate_config(config)

    def test_rejects_example_access_audience(self):
        config = valid_config()
        config["services"]["app"]["environment"]["CF_ACCESS_AUD"] = (
            "your-access-application-audience"
        )
        with self.assertRaisesRegex(ValueError, "application audience"):
            validate_config(config)

    def test_rejects_ci_access_values(self):
        config = valid_config()
        config["services"]["app"]["environment"] = {
            "CF_ACCESS_TEAM": "ci-test",
            "CF_ACCESS_AUD": "ci-test-audience",
        }
        with self.assertRaisesRegex(ValueError, "team slug"):
            validate_config(config)

    def test_rejects_shared_tunnel_and_ollama_network(self):
        config = valid_config()
        config["services"]["ollama"]["networks"]["egress"] = {}
        with self.assertRaisesRegex(ValueError, "unexpected Docker network"):
            validate_config(config)

    def test_rejects_publicly_published_service_ports(self):
        config = valid_config()
        config["services"]["egress-proxy"]["ports"] = ["3128:3128"]
        with self.assertRaisesRegex(ValueError, "publish a host port"):
            validate_config(config)

    def test_rejects_extra_network_attachment(self):
        config = valid_config()
        config["services"]["cloudflared"]["networks"]["backend"] = {}
        with self.assertRaisesRegex(ValueError, "unexpected Docker network"):
            validate_config(config)

    def test_rejects_non_internal_application_network(self):
        config = valid_config()
        config["networks"]["ingress"]["internal"] = False
        with self.assertRaisesRegex(ValueError, "must be internal"):
            validate_config(config)

    def test_rejects_unbounded_container_logs(self):
        config = valid_config()
        config["services"]["app"]["logging"]["options"].pop("max-size")
        with self.assertRaisesRegex(ValueError, "log rotation"):
            validate_config(config)

    def test_preflight_runs_compose_from_repository_root(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            secret = root / "secrets" / "cloudflared-token"
            secret.parent.mkdir()
            secret.write_text("test-token", encoding="utf-8")
            secret.chmod(0o600)
            result = type("Result", (), {"stdout": json.dumps(valid_config())})()

            with patch("deploy.check_compose.subprocess.run", return_value=result) as run:
                self.assertEqual(main(root), 0)

            self.assertEqual(run.call_args.kwargs["cwd"], root)
            self.assertEqual(run.call_args.args[0], ["docker", "compose", "config", "--format", "json"])

    @unittest.skipIf(os.name == "nt", "Unix file permission bits are not available on Windows")
    def test_preflight_rejects_group_or_other_readable_tunnel_token(self):
        with TemporaryDirectory() as directory:
            secret = Path(directory) / "secrets" / "cloudflared-token"
            secret.parent.mkdir()
            secret.write_text("test-token", encoding="utf-8")
            secret.chmod(0o644)

            with patch("deploy.check_compose.subprocess.run") as run:
                self.assertEqual(main(Path(directory)), 1)

            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()