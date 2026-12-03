#!/bin/bash
set -euo pipefail

SCRIPT="$(readlink -f "$0")"
SCRIPT_ARGS=("$@")
SCRIPT_HOME="$(dirname "$SCRIPT")"
##############################################
_start_signal_prefix="Start_pipeline_"
_running_signal_prefix="Running_pipeline_"
_done_signal_prefix="Finished_pipeline_"
##############################################
ENV_NAME="${1:-local}"
ENV_NAME_UC="$(echo "$ENV_NAME" | tr '[:lower:]' '[:upper:]')"
DROPZONE_BASE=${DROPZONE_BASE:-/home/lod_pipeline/hdb_dropzone}
DROPZONE_DIR=${DROPZONE_DIR:-${DROPZONE_BASE%/}/${ENV_NAME_UC}}
START_SIGNAL_FOLDER="${START_SIGNAL_FOLDER:-${DROPZONE_DIR%/}/Pipeline}"
##############################################
debug() {
  if [ "${DEBUG:-false}" = "true" ]; then
    echo "$(date -u +%FT%TZ) ($$) [DEBUG] $*"
  fi
}
findSignal() {
  find "$START_SIGNAL_FOLDER" -maxdepth 1 -type f -name "${1}*.txt" | sort -V | head -1
}
findRunningSignal() {
  findSignal "$_running_signal_prefix"
}
findStartSignal() {
  findSignal "$_start_signal_prefix"
}
loadSetting() {
  # $1 setting
  # $2 fallback
  # $3 input
  local value
  value=$(grep -i "^$1[:=]" "$3" | sed -E 's/^[^:=]+[:=]//; s/ //g' | head -1)
  if [ -z "${value:-}" ]; then
    echo "$2"
  else
    echo "$value"
  fi
}
##############################################

# Determine default settings
case "$ENV_NAME" in
  prod)
    branch=main
    ;;
  *)
    branch=develop
    ;;
esac

startSignal="$(findStartSignal)"
[ -z "$startSignal" ] && { debug "No start-signal found in '$(readlink -f "$START_SIGNAL_FOLDER")'"; exit 0; }
[ -r "$startSignal" ] || { debug "Could not read start-signal '$startSignal'"; exit 1; }

runningSignal="$(findRunningSignal)"
[ -z "$runningSignal" ] || { debug "Detected running pipeline: '$runningSignal'; STOP"; exit 0; }

exec 999<"$SCRIPT_HOME"

# Lock the start-signal for execution
flock -sn 999 || { debug "Could not acquire lock on '$SCRIPT_HOME'"; exit 0; }

# Extract the run-id
RUN_ID="$(basename "$startSignal" .txt | sed "s/$_start_signal_prefix//")"
# Extract further run-parameters for the pipeline
branch="$(loadSetting branch "$branch" "$startSignal")"
target_env="$(loadSetting target-env "$ENV_NAME" "$startSignal")"

debug "Starting ($ENV_NAME) Pipeline with runID $RUN_ID"
GIT_REV=""
if [ "${GIT_AUTO_UPDATE:-false}" == "true" ]; then
  # Acquire write-lock on the current directory
  flock -xn 999 || { debug "Could not acquire write-lock"; exit 0; }
  _cwd="$(pwd)"
  cd "${SCRIPT_HOME}" || exit 2

  # Update the codebase
  _before="$(git rev-parse HEAD)"
  (git reset -q --hard HEAD && git fetch -q -f && git checkout -q -f "$branch" && git pull -q --ff-only -f) || {
    echo "Failed to update git from remote"
    exit 9
  }
  _after="$(git rev-parse HEAD)"
  cd "$_cwd"
  if [[ "$_before" != "$_after" ]]; then
    # Disable auto-update to avoid an endless cycle
    export GIT_AUTO_UPDATE=false
    debug "git pull/checkout changed the codebase, restarting $0"
    # Relaunch the script, FDs and locks should be kept
    exec "$0" "${SCRIPT_ARGS[@]}"
  fi
  GIT_REV="$_after"
else
  GIT_REV="$(cd "$SCRIPT_HOME" && git rev-parse HEAD)"
fi
# Make sure we have the correct branch name
branch=$(cd "$SCRIPT_HOME" && git rev-parse --abbrev-ref HEAD)
# From now on, a read-lock is sufficient
flock -sn 999 || { debug "Could not acquire read-lock"; exit 0; }

# Check again that we're still alone
LOCK_FILE="$START_SIGNAL_FOLDER/$(basename "$SCRIPT" ".sh").lock"
if ! ( set -o noclobber; echo $$ > "$LOCK_FILE" ) 2>/dev/null; then
    debug "Already running (PID $(cat "$LOCK_FILE"))"
    exit 1
fi
trap 'rm -f "$LOCK_FILE"' EXIT
runningSignal="$(findRunningSignal)"
[ -z "$runningSignal" ] || { debug "Detected running pipeline: '$runningSignal'; STOP"; exit 0; }

# Create Running-Signal
_runFile="$START_SIGNAL_FOLDER/${_running_signal_prefix}${RUN_ID}.txt"
cat >"$_runFile" <<EOF
Started: $(date -u +%FT%TZ)
  Run ID: $RUN_ID
  Env: $ENV_NAME
  Branch: $branch
  Git-Rev: $GIT_REV
  Target-Env: $target_env
EOF
# Move start-signal out of the way
mkdir -p "$START_SIGNAL_FOLDER/done"
echo "Started: $(date -u +%FT%TZ)" >>"$startSignal"
mv "$startSignal" "$START_SIGNAL_FOLDER/done/"

export PYENV_VERSION=3.12.1
PY_VENV="${PY_VENV:-/home/lod_pipeline/venv-ld-pipeline-2024/}"

if [ -n "${LD_LIBRARY_PATH:-}" ] && [[ ":$LD_LIBRARY_PATH:" != *":/home/lod_pipeline/openssl_1_1_1/lib:"* ]]; then
  export LD_LIBRARY_PATH="/home/lod_pipeline/openssl_1_1_1/lib:$LD_LIBRARY_PATH"
fi

ARGS=(
  --env "$ENV_NAME"
  --runId "$RUN_ID"
  --targetEnv "$target_env"
  --config "$SCRIPT_HOME/config.ini"
)
if [ -f "$SCRIPT_HOME/$ENV_NAME.ini" ]; then
  ARGS+=(--config "$SCRIPT_HOME/$ENV_NAME.ini")
fi
if [ -f "$SCRIPT_HOME/config-$ENV_NAME.ini" ]; then
  ARGS+=(--config "$SCRIPT_HOME/config-$ENV_NAME.ini")
fi

NOTIFY_ARGS=(
  --environment "$ENV_NAME_UC"
  --runId "$RUN_ID"
  --branch "$branch"
  --targetEnv "$(echo "$target_env" | tr '[:lower:]' '[:upper:]')"
)
"${SCRIPT_HOME:-.}/scripts/teams-notify.sh" pipeline-status --status started --icon "🚀" "${NOTIFY_ARGS[@]}"
(
  cd "$SCRIPT_HOME" || { debug "Could not change to '$SCRIPT_HOME'"; exit 2; }
  debug "${PY_VENV%/}/bin/python" "${SCRIPT_HOME}/run_pipeline.py" "${ARGS[@]}"
  "${PY_VENV%/}/bin/python" "${SCRIPT_HOME}/run_pipeline.py" "${ARGS[@]}"
) || {
  exit_code="$?"
  _log_file="${DROPZONE_DIR}/logs/pipeline_${ENV_NAME}_${RUN_ID}.log"
  if [ -r "$_log_file" ]; then
    error_details="\`\`\`pipeline_${ENV_NAME}_${RUN_ID}.log
$(tail -n10 "$_log_file")
\`\`\`"
  else
    error_details="run_pipeline.py stopped with status $exit_code."
  fi
  "${SCRIPT_HOME:-.}/scripts/teams-notify.sh" pipeline-error --exitCode "$exit_code" --errorDetails "$error_details" "${NOTIFY_ARGS[@]}"
  exit "${exit_code}"
}

echo "Completed: $(date -u +%FT%TZ)" >>"$_runFile"
mv -f "$_runFile" "$START_SIGNAL_FOLDER/${_done_signal_prefix}${RUN_ID}.txt"
# Keep only the latest signal files (see scripts/rotate_signals.sh)
"${SCRIPT_HOME:-.}/scripts/rotate_signals.sh" "$START_SIGNAL_FOLDER" || debug "Could not rotate the signal files"
"${SCRIPT_HOME:-.}/scripts/teams-notify.sh" pipeline-status --status finished --icon "🏁" "${NOTIFY_ARGS[@]}"
debug "Pipeline run $RUN_ID completed."
