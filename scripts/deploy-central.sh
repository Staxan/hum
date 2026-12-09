#!/usr/bin/env bash
# Централизованная установка hum 0.2.0.
#
# Скрипт не запускается автоматически из репозитория и по умолчанию только
# показывает план. Выполняйте вручную после проверки путей.
set -euo pipefail

SOURCE="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
HERMES_ROOT="${HERMES_ROOT:-$HOME/.hermes}"
CENTRAL="$HERMES_ROOT/plugins/hum"
PROFILE_ROOT="$HERMES_ROOT/profiles"

echo "Источник:   $SOURCE"
echo "Центральный: $CENTRAL"
echo "Профили:    $PROFILE_ROOT"
echo
echo "Будет выполнено:"
echo "  1) скопировать единственный физический source в $CENTRAL"
echo "  2) заменить копии $PROFILE_ROOT/*/plugins/hum на symlink -> $CENTRAL"
echo "  3) удалить локальный watcher.lock/server.lock не нужно: они singleton"
echo

if [[ "${HUM_APPLY:-0}" != "1" ]]; then
  echo "Это безопасный dry-run. Для применения: HUM_APPLY=1 $0"
  exit 0
fi

[[ -f "$SOURCE/plugin.yaml" ]] || { echo "Не найден plugin.yaml в $SOURCE" >&2; exit 1; }
mkdir -p "$(dirname "$CENTRAL")"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="$HERMES_ROOT/hum/backups/central-$STAMP"
mkdir -p "$BACKUP"
if [[ -e "$CENTRAL" || -L "$CENTRAL" ]]; then
  cp -a "$CENTRAL" "$BACKUP/hum"
fi
rm -rf "$CENTRAL"
mkdir -p "$CENTRAL"
cp -a "$SOURCE/." "$CENTRAL/"
# Репозиторий не должен попасть в установленное расширение.
rm -rf "$CENTRAL/.git" "$CENTRAL/__pycache__" "$CENTRAL/tests/__pycache__"

if [[ -d "$PROFILE_ROOT" ]]; then
  for profile in "$PROFILE_ROOT"/*; do
    [[ -d "$profile" ]] || continue
    target="$profile/plugins/hum"
    [[ -e "$target" || -L "$target" ]] || continue
    if [[ -e "$target" && ! -L "$target" ]]; then
      mkdir -p "$BACKUP/profiles/$(basename "$profile")"
      cp -a "$target" "$BACKUP/profiles/$(basename "$profile")/hum"
    fi
    rm -rf "$target"
    mkdir -p "$(dirname "$target")"
    ln -s "$CENTRAL" "$target"
    echo "symlink: $target -> $CENTRAL"
  done
fi

echo "Готово. Резервная копия: $BACKUP"
echo "Перезапустите общий multiplex Gateway один раз."
