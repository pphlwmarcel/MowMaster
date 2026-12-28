"""Repository metadata, syntax, version sync, and translation parity tests."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parent.parent
COMP = ROOT / "custom_components" / "mowmaster"


def _flatten_keys(data: dict, prefix: str = "") -> set[str]:
    out: set[str] = set()
    for key, val in data.items():
        full = f"{prefix}.{key}" if prefix else key
        if isinstance(val, dict):
            out |= _flatten_keys(val, full)
        else:
            out.add(full)
    return out


class TestMetadataAndConsistency(unittest.TestCase):
    """Guard Hassfest, HACS, version sync, translations, and hygiene rules."""

    def test_python_files_parse(self) -> None:
        for path in sorted(COMP.glob("*.py")):
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

    def test_manifest_key_order_and_categories(self) -> None:
        manifest = json.loads((COMP / "manifest.json").read_text(encoding="utf-8"))
        keys = list(manifest.keys())
        self.assertEqual(keys[:2], ["domain", "name"])
        self.assertEqual(keys[2:], sorted(keys[2:]))
        self.assertEqual(manifest["categories"], ["garden_plants"])

    def test_version_synchronized(self) -> None:
        manifest_ver = json.loads((COMP / "manifest.json").read_text(encoding="utf-8"))["version"]
        const_text = (COMP / "const.py").read_text(encoding="utf-8")
        const_match = re.search(r'INTEGRATION_VERSION\s*=\s*"([^"]+)"', const_text)
        self.assertIsNotNone(const_match)
        readme_text = (ROOT / "README.md").read_text(encoding="utf-8")
        badge_match = re.search(r"version-([0-9]+\.[0-9]+\.[0-9]+)-blue", readme_text)
        self.assertIsNotNone(badge_match)
        readme_de_text = (ROOT / "README.de.md").read_text(encoding="utf-8")
        badge_de_match = re.search(r"version-([0-9]+\.[0-9]+\.[0-9]+)-blue", readme_de_text)
        self.assertIsNotNone(badge_de_match)
        self.assertEqual(manifest_ver, const_match.group(1))
        self.assertEqual(manifest_ver, badge_match.group(1))
        self.assertEqual(manifest_ver, badge_de_match.group(1))
        self.assertIn("](README.de.md)", readme_text)
        self.assertIn("](README.md)", readme_de_text)

    def test_translations_source_and_parity(self) -> None:
        strings_raw = (COMP / "strings.json").read_text(encoding="utf-8")
        en_raw = (COMP / "translations" / "en.json").read_text(encoding="utf-8")
        de_raw = (COMP / "translations" / "de.json").read_text(encoding="utf-8")
        self.assertEqual(strings_raw, en_raw)
        k_en = _flatten_keys(json.loads(en_raw))
        k_de = _flatten_keys(json.loads(de_raw))
        self.assertEqual(k_en, k_de)

    def test_no_personal_examples_or_invalid_icon_or_redundant_images(self) -> None:
        forbidden = ("bobbi", "rasen_naesse_score", "Homematic Ch3", "shaping-polygon")
        targets = list(COMP.glob("*.py")) + [
            COMP / "strings.json",
            COMP / "translations" / "en.json",
            COMP / "translations" / "de.json",
            COMP / "services.yaml",
        ]
        for path in targets:
            text = path.read_text(encoding="utf-8")
            for term in forbidden:
                self.assertNotIn(term, text, f"Found '{term}' in {path}")
        self.assertTrue((COMP / "brand" / "icon.png").is_file())
        self.assertTrue((COMP / "brand" / "icon@2x.png").is_file())
        self.assertFalse((ROOT / "images").exists())
        self.assertIn("SensorDeviceClass.TEMPERATURE_DELTA", (COMP / "sensor.py").read_text(encoding="utf-8"))
        self.assertIn("UnitOfTime.DAYS", (COMP / "sensor.py").read_text(encoding="utf-8"))
