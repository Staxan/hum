"""Установка из архива для чистого профиля или изолированная проверка."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--check', action='store_true', help='Проверить во временном каталоге')
args = parser.parse_args()
with tempfile.TemporaryDirectory() as scratch:
    if args.check:
        os.environ['HERMES_HOME'] = scratch
        os.environ.pop('HERMES_PROFILE', None)
    home = Path(subprocess.check_output(['hermes', 'config', 'path'], text=True).strip()).parent
    if not home.is_absolute() or (args.check and home != Path(scratch)):
        sys.exit('Не удалось подтвердить каталог Hermes')
    plugins = home / 'plugins'
    target = plugins / 'hum'
    if target.exists() or target.is_symlink():
        sys.exit(f'Уже существует {target}. Изменения не внесены.')
    plugins.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=plugins) as stage:
        with zipfile.ZipFile(sys.argv[0]) as package:
            package.extractall(stage, [n for n in package.namelist() if n.startswith('hum/')])
        folder = Path(stage) / 'hum'
        subprocess.run(['hermes', 'plugins', 'doctor', '--ci', str(folder)], check=True)
        if not args.check:
            folder.rename(target)
    if not args.check:
        print(f'Файлы размещены в {target}. Включение через Hermes…', flush=True)
        subprocess.run(['hermes', 'plugins', 'enable', 'hum'], check=True)
        print('Запустите Gateway или перезапустите его после завершения текущих задач.')
