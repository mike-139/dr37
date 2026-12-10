#!/usr/bin/env bash
# DR-37 - alle Pruefreihen.
#
#   bash run-tests.sh        alles
#   bash run-tests.sh -v     volle Ausgabe jeder Reihe
#
# Jede Datei tests/*-test.py und tests/*-test.js ist eine Reihe. Sie
# endet mit Rueckgabewert 0, wenn alles besteht. Eine Reihe, die nicht
# 0 liefert, zaehlt als Fehler - auch wenn sie keine FEHLER-Zeile druckt.
set -u
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
VOLL=0
[ "${1:-}" = "-v" ] && VOLL=1

gesamt=0
rot=0
for datei in tests/*-test.py tests/*-test.js; do
  [ -e "$datei" ] || continue
  gesamt=$((gesamt + 1))
  case "$datei" in
    *.py) befehl=("$PY" "$datei") ;;
    *.js) befehl=(node "$datei") ;;
  esac
  ausgabe="$("${befehl[@]}" 2>&1)"
  code=$?
  if [ $code -eq 0 ]; then
    echo "ok     $datei"
    [ $VOLL -eq 1 ] && echo "$ausgabe"
  else
    rot=$((rot + 1))
    echo "FEHLER $datei (Rueckgabe $code)"
    echo "$ausgabe" | tail -n 25
  fi
done

echo
echo "Reihen: $gesamt, davon fehlgeschlagen: $rot"
# Null Reihen ist kein Erfolg, sondern ein falsches Verzeichnis.
[ $gesamt -gt 0 ] && [ $rot -eq 0 ]
