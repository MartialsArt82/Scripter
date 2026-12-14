#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
output=${1:?Output path required}
mkdir -p "$(dirname "$output")"
print_flags=$(pkg-config --cflags --libs gtk+-3.0 poppler-glib)
read -r -a flags <<< "$print_flags"
"${CC:-cc}" -O2 -Wall -Wextra -Werror "$root/tools/linux-print.c" -o "$output" "${flags[@]}"
