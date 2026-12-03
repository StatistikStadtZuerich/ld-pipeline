#!/bin/bash
# Räumt die Trigger-Dateien im Signal-Ordner (…/HDB_Dropzone/<ENV>/Pipeline) auf,
# damit dort nur der aktuelle Status sichtbar ist:
#
#   Pipeline/          die letzten $KEEP_SIGNALS Finished_pipeline_* und Finished_fastview_*
#   Pipeline/done/     die letzten $KEEP_SIGNALS Start_pipeline_* und Start_fastview_*
#   Pipeline/failed/   die letzten $KEEP_SIGNALS Failed_fastview_*
#
# Ältere Dateien werden gelöscht. "Die letzten" richtet sich nach der Änderungszeit,
# nicht nach dem Namen (es sind mehrere Namensschemata für die Run-ID im Umlauf).
# run_pipeline.sh/run_fast_view.sh schreiben vor dem Verschieben eine Zeile in jedes
# Signal, die Änderungszeit ist also der Zeitpunkt des Starts bzw. Abschlusses.
# Offene Signale (Start_*, Running_* im Pipeline-Ordner), Lock-Dateien und alle
# anderen Dateien bleiben unberührt.
#
# Usage: scripts/rotate_signals.sh <signal-folder>
#        (ohne Argument wird $START_SIGNAL_FOLDER verwendet)
set -uo pipefail

SIGNAL_FOLDER="${1:-${START_SIGNAL_FOLDER:-}}"
KEEP_SIGNALS="${KEEP_SIGNALS:-10}"

log() {
  echo "$(date -u +%FT%TZ) ($$) [rotate_signals] $*"
}

[ -n "$SIGNAL_FOLDER" ] || { echo "Usage: $0 <signal-folder>" >&2; exit 1; }
[[ "$KEEP_SIGNALS" =~ ^[0-9]+$ ]] || { echo "KEEP_SIGNALS must be a number, got '$KEEP_SIGNALS'" >&2; exit 1; }
[ -d "$SIGNAL_FOLDER" ] || { log "Signal folder not found: '$SIGNAL_FOLDER'"; exit 0; }

DONE_DIR="${SIGNAL_FOLDER%/}/done"
FAILED_DIR="${SIGNAL_FOLDER%/}/failed"

# Verschiebt alle Dateien mit dem Muster $1 aus dem Signal-Ordner nach $2.
moveSignals() {
  local pattern="$1" target="$2" file
  mkdir -p "$target" || return 1
  while IFS= read -r -d '' file; do
    # Ein parallel laufender Wächter kann die Datei schon verschoben haben.
    mv -f -- "$file" "$target/" 2>/dev/null || true
  done < <(find "$SIGNAL_FOLDER" -maxdepth 1 -type f -name "$pattern" -print0)
}

# Behält in $1 die $KEEP_SIGNALS jüngsten Dateien mit dem Muster $2, löscht den Rest.
keepNewest() {
  local dir="$1" pattern="$2" old=()
  [ -d "$dir" ] || return 0
  # Jüngste zuerst; bei gleicher Änderungszeit entscheidet der Name.
  mapfile -d '' -t old < <(
    find "$dir" -maxdepth 1 -type f -name "$pattern" -printf '%T@\t%p\0' \
      | sort -z -t $'\t' -k1,1nr -k2,2r \
      | tail -z -n +"$((KEEP_SIGNALS + 1))" \
      | cut -z -f2-
  )
  [ "${#old[@]}" -gt 0 ] || return 0
  rm -f -- "${old[@]}"
  log "Removed ${#old[@]} old '$pattern' file(s) from '$dir'"
}

# Failed-Signale gehören nach failed/ (run_fast_view.sh legt sie dort direkt ab;
# das holt ältere Signale aus der Zeit davor nach).
moveSignals "Failed_fastview_*.txt" "$FAILED_DIR"

keepNewest "$SIGNAL_FOLDER" "Finished_pipeline_*.txt"
keepNewest "$SIGNAL_FOLDER" "Finished_fastview_*.txt"
keepNewest "$DONE_DIR" "Start_pipeline_*.txt"
keepNewest "$DONE_DIR" "Start_fastview_*.txt"
keepNewest "$FAILED_DIR" "Failed_fastview_*.txt"
