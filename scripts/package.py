"""Собрать локальный установщик из явного списка файлов."""
from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parents[1]
files = """__init__.py server.py connector.py dashboard.py restart_helper.py rules.py
profile_store.py migration.py agent_proxy.py portable.py catalog.py providers.py favorites.py model_check.py watcher.py plugin.yaml README.md
web/app.js web/i18n.js web/style.css web/settings.css web/settings.js web/index.html""".split()
with ZipFile(sys.argv[1], 'x', ZIP_DEFLATED) as archive:
    archive.write(root / 'scripts/install_local.py', '__main__.py')
    for name in files:
        archive.write(root / name, 'hum/' + name)
