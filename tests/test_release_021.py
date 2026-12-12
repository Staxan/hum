"""Регрессионные тесты релиза hum 0.2.1.

Проверяют единый номер версии в манифесте, HTTP-сервере, документации и
видимом заголовке веб-интерфейса.
"""

from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.2.1"


class Version021Test(unittest.TestCase):
    """Версия 0.2.1 единообразно отображается во всех пользовательских точках."""

    def test_manifest_uses_version_021(self):
        manifest = (ROOT / "plugin.yaml").read_text(encoding="utf-8")
        self.assertIn(f"version: {VERSION}", manifest)

    def test_http_server_reports_version_021(self):
        server = (ROOT / "server.py").read_text(encoding="utf-8")
        self.assertIn(f'server_version = "hum/{VERSION}"', server)

    def test_readme_reports_version_021(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"Версия: **{VERSION}**", readme)

    def test_web_heading_shows_version_next_to_catalog_title(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn(f"Каталог моделей UnoRouter hum {VERSION}", html)

    def test_version_is_consistent_across_release_files(self):
        expected = {
            "plugin.yaml": f"version: {VERSION}",
            "server.py": f'hum/{VERSION}',
            "README.md": f"Версия: **{VERSION}**",
            "web/index.html": f"UnoRouter hum {VERSION}",
        }
        for relative, marker in expected.items():
            with self.subTest(file=relative):
                self.assertIn(marker, (ROOT / relative).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
