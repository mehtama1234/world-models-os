"""Validation tests for `deploy/production/compose.oidc-gateway.yaml.example`."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import unittest

try:
    import yaml as _pyyaml
except ImportError:  # pragma: no cover - stdlib fallback when PyYAML is absent
    _pyyaml = None


OVERLAY_PATH = Path(__file__).resolve().parent / "compose.oidc-gateway.yaml.example"


def _parse_scalar(raw: str) -> Any:
    val = raw.strip()
    if not val:
        return ""
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        return val[1:-1]
    if val == "true":
        return True
    if val == "false":
        return False
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(part) for part in inner.split(",")]
    return val


def _parse_yaml_stdlib(text: str) -> dict[str, Any]:
    """Minimal indentation-aware YAML subset parser for Compose overlay validation."""
    lines: list[tuple[int, str]] = []
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        lines.append((indent, stripped))

    def _parse_block(index: int, expected_indent: int) -> tuple[Any, int]:
        if index >= len(lines):
            return {}, index
        is_list = lines[index][1].startswith("- ")
        if is_list:
            items: list[Any] = []
            while index < len(lines):
                indent, content = lines[index]
                if indent < expected_indent:
                    break
                if indent > expected_indent or not content.startswith("- "):
                    break
                items.append(_parse_scalar(content[2:]))
                index += 1
            return items, index

        mapping: dict[str, Any] = {}
        while index < len(lines):
            indent, content = lines[index]
            if indent < expected_indent:
                break
            if indent > expected_indent:
                break
            key, sep, rest = content.partition(":")
            if not sep:
                index += 1
                continue
            key = key.strip()
            rest = rest.strip()
            index += 1
            if rest:
                mapping[key] = _parse_scalar(rest)
            else:
                if index < len(lines) and lines[index][0] > indent:
                    child, index = _parse_block(index, lines[index][0])
                    mapping[key] = child
                else:
                    mapping[key] = {}
        return mapping, index

    parsed, _ = _parse_block(0, 0)
    if not isinstance(parsed, dict):
        raise AssertionError("Top-level Compose overlay must be a mapping")
    return parsed


def load_compose_overlay(path: Path) -> dict[str, Any]:
    raw_text = path.read_text(encoding="utf-8")
    if _pyyaml is not None:
        loaded = _pyyaml.safe_load(raw_text)
        assert isinstance(loaded, dict)
        return loaded
    return _parse_yaml_stdlib(raw_text)


class TestOidcComposeOverlay(unittest.TestCase):
    def setUp(self) -> None:
        self.assertTrue(OVERLAY_PATH.is_file(), f"Missing overlay file: {OVERLAY_PATH}")
        self.raw_text = OVERLAY_PATH.read_text(encoding="utf-8")
        self.doc = load_compose_overlay(OVERLAY_PATH)

    def test_header_declares_reference_template_boundary(self) -> None:
        header_lines = [
            line for line in self.raw_text.splitlines()[:20] if line.strip().startswith("#")
        ]
        header = "\n".join(header_lines).lower()
        self.assertIn("reference", header)
        self.assertIn("does not prove live", header)
        self.assertIn("oidc", header)

    def test_oidc_gateway_service_hardening_and_mounts(self) -> None:
        services = self.doc.get("services", {})
        self.assertIn("oidc-gateway", services)
        gw = services["oidc-gateway"]

        self.assertIs(gw.get("read_only"), True)
        self.assertIn("no-new-privileges:true", gw.get("security_opt", []))
        self.assertIn("ALL", gw.get("cap_drop", []))
        self.assertTrue(gw.get("user"), "oidc-gateway must run as an explicit non-root user")
        self.assertNotEqual(str(gw.get("user")).strip(), "0")
        self.assertNotEqual(str(gw.get("user")).strip(), "root")

        ports = [str(p) for p in gw.get("ports", [])]
        self.assertTrue(ports, "oidc-gateway must bind a loopback proxy port")
        self.assertTrue(
            all(p.startswith("127.0.0.1:") for p in ports),
            f"Expected loopback-only port bindings, got: {ports}",
        )

        volumes = [str(v) for v in gw.get("volumes", [])]
        self.assertTrue(
            any("policy.json:ro" in v for v in volumes),
            f"Expected read-only policy.json mount in {volumes}",
        )
        self.assertTrue(
            any("jwks.json:ro" in v for v in volumes),
            f"Expected read-only jwks.json mount in {volumes}",
        )

    def test_oidc_gateway_environment_and_token_isolation(self) -> None:
        services = self.doc.get("services", {})
        gw = services["oidc-gateway"]
        api = services.get("api", {})
        frontend = services.get("frontend", {})

        gw_env = gw.get("environment", {})
        api_env = api.get("environment", {})
        frontend_env = frontend.get("environment", {})

        self.assertIn("WORLDOS_OIDC_POLICY_PATH", gw_env)
        self.assertIn("WORLDOS_OIDC_JWKS_PATH", gw_env)
        self.assertIn("WORLDOS_API_TOKEN", gw_env)
        self.assertIn("WORLDOS_API_TOKEN", api_env)

        # Frontend must NEVER receive WORLDOS_API_TOKEN or related API write secrets.
        for forbidden_key in (
            "WORLDOS_API_TOKEN",
            "WORLDOS_API_TOKEN_FILE",
            "WORLDOS_API_WRITE_TOKEN",
            "NEXT_PUBLIC_WORLDOS_API_TOKEN",
        ):
            self.assertNotIn(forbidden_key, frontend_env)
        for val in frontend_env.values():
            self.assertNotIn("WORLDOS_API_TOKEN", str(val))
        self.assertNotIn("worldos_api_token", frontend.get("secrets", []))


if __name__ == "__main__":
    unittest.main()
