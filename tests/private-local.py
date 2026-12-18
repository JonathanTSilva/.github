"""Offline contract tests for the reusable workflow pilot routes."""

import json
from pathlib import Path
import re
from types import SimpleNamespace
import unittest

import yaml


WORKFLOWS = Path(".github/workflows")
PILOTS = {
    "JonathanTSilva/verto-premium": "verto-premium-linux",
    "JonathanTSilva/verto": "verto-desktop-linux",
}


def load(name):
    return yaml.load((WORKFLOWS / f"{name}.yml").read_text(), Loader=yaml.BaseLoader)


def evaluate(expression, repository, **inputs):
    """Evaluate the limited boolean/JSON syntax used by these workflow expressions."""
    expression = expression.removeprefix("${{").removesuffix("}}").strip()
    expression = re.sub(r"!(?!=)", "not ", expression)
    expression = expression.replace("&&", "and").replace("||", "or")
    expression = re.sub(r"\binputs\.([a-z-]+)", r'inputs["\1"]', expression)
    return eval(
        expression,
        {"__builtins__": {}},
        {
            "inputs": inputs,
            "github": SimpleNamespace(
                repository=repository,
                event_name="pull_request",
                event=SimpleNamespace(repository=SimpleNamespace(default_branch="main")),
                ref="refs/heads/main",
            ),
            "fromJSON": json.loads,
            "format": str.format,
        },
    )


class PrivateLocalTest(unittest.TestCase):
    def test_routing(self):
        defaults = {
            "private-local": False,
            "private-storage-disabled": False,
            "runner-label": "",
        }
        for name in ("pr-hygiene", "lint-docs", "security", "node"):
            workflow = load(name)
            for job, definition in workflow["jobs"].items():
                route = definition["runs-on"]
                with self.subTest(workflow=name, job=job):
                    if route == "ubuntu-latest":
                        # Public-only security jobs must skip every local pilot call.
                        self.assertIn(job, ("dependency-review", "scorecard"))
                        for repository, label in PILOTS.items():
                            self.assertFalse(evaluate(
                                definition["if"], repository,
                                **(defaults | {"public": True}),
                            ))
                            self.assertFalse(evaluate(
                                definition["if"], repository,
                                **(defaults | {"public": True, "private-local": True,
                                               "private-storage-disabled": True, "runner-label": label}),
                            ))
                        continue

                    self.assertEqual(
                        evaluate(route, "JonathanTSilva/public-repo", **defaults),
                        ["ubuntu-latest"],
                    )
                    for repository, label in PILOTS.items():
                        local = {
                            "private-local": True,
                            "private-storage-disabled": True,
                            "runner-label": label,
                        }
                        self.assertEqual(
                            evaluate(route, repository, **local),
                            ["self-hosted", "Linux", "X64", label],
                        )
                        for bad in (
                            defaults,
                            local | {"runner-label": "ubuntu-latest"},
                            local | {"runner-label": ""},
                            local | {"private-storage-disabled": False},
                            local | {"private-local": False},
                        ):
                            with self.assertRaises(ValueError):
                                evaluate(route, repository, **bad)
                        with self.assertRaises(ValueError):
                            evaluate(route, "JonathanTSilva/public-repo", **local)

    def test_storage(self):
        steps = load("node")["jobs"]["check"]["steps"]
        setup = next(step for step in steps if "actions/setup-node@" in step.get("uses", ""))
        upload = next(step for step in steps if "actions/upload-artifact@" in step.get("uses", ""))
        self.assertEqual(setup["with"]["cache"], "${{ !inputs.private-storage-disabled && 'pnpm' || '' }}")
        self.assertEqual(setup["with"]["package-manager-cache"], "${{ !inputs.private-storage-disabled }}")
        self.assertIn("!inputs.private-storage-disabled", upload["if"])
        for name in ("lint-docs", "pr-hygiene", "security", "node"):
            for job in load(name)["jobs"].values():
                for step in job["steps"]:
                    if "uses" in step:
                        self.assertRegex(step["uses"], r"@[0-9a-f]{40}$")
                    if "actions/checkout@" in step.get("uses", ""):
                        self.assertEqual(step["with"]["persist-credentials"], "false")
        gitleaks = load("security")["jobs"]["gitleaks"]["steps"]
        action = next(step for step in gitleaks if "gitleaks/gitleaks-action@" in step.get("uses", ""))
        local = next(step for step in gitleaks if step.get("name") == "Secret scan without Actions storage")
        self.assertEqual(action["if"], "${{ !inputs.private-storage-disabled }}")
        self.assertEqual(local["if"], "inputs.private-storage-disabled")
        self.assertIn("sha256sum -c", local["run"])
        self.assertIn("git --redact=100", local["run"])


if __name__ == "__main__":
    unittest.main()
