#!/bin/bash
set -euo pipefail

BACKUP_SOURCE_DIR="${WORKSPACE_BACKUP_SOURCE_DIR:-/Users/chat/claude}"
BACKUP_DIR="${WORKSPACE_BACKUP_DIR:-/Users/chat/backups}"
BACKUP_KEEP="${WORKSPACE_BACKUP_KEEP:-1}"
CASE_FILE="${ORDER_REVIEW_CASE_FILE:-/Users/chat/Library/Application Support/Order Review/sqlite/CURRENT.json}"
EVENT_FILE="${ORDER_REVIEW_EVENT_FILE:-/Users/chat/Library/Application Support/Order Review/recommendation-events.jsonl}"
CASE_BACKUP_INCLUDE="${ORDER_REVIEW_CASE_BACKUP_INCLUDE:-3}"
ORDER_REVIEW_SOURCE_DIR="${ORDER_REVIEW_SOURCE_DIR:-/Users/chat/claude/order-review/src}"
ORDER_REVIEW_PYTHON="${ORDER_REVIEW_PYTHON:-/Users/chat/miniconda3/bin/python3.13}"
HEALTH_FILE="${ORDER_REVIEW_HEALTH_FILE:-$BACKUP_DIR/order-review-health.txt}"
DEGRADED=0

if ! [[ "$BACKUP_KEEP" =~ ^[1-9][0-9]*$ ]]; then
  echo "[backup] invalid WORKSPACE_BACKUP_KEEP: $BACKUP_KEEP" >&2
  exit 2
fi
if ! [[ "$CASE_BACKUP_INCLUDE" =~ ^[1-9][0-9]*$ ]]; then
  echo "[backup] invalid ORDER_REVIEW_CASE_BACKUP_INCLUDE: $CASE_BACKUP_INCLUDE" >&2
  exit 2
fi

mkdir -p "$BACKUP_DIR"
BACKUP_FILE="$BACKUP_DIR/workspace-$(date +%Y%m%d-%H%M%S)-$$.tar.gz"
ARCHIVE_TEMP=$(mktemp "$BACKUP_DIR/.workspace-backup.XXXXXX")
STAGING_DIR=$(mktemp -d "${TMPDIR:-/tmp}/workspace-backup.XXXXXX")
HEALTH_TEMP=""

cleanup() {
  rm -f "$ARCHIVE_TEMP"
  if [[ -n "$HEALTH_TEMP" ]]; then
    rm -f "$HEALTH_TEMP"
  fi
  rm -rf "$STAGING_DIR"
}
trap cleanup EXIT

mkdir -p "$STAGING_DIR/order-review-data"

if PYTHONPATH="$ORDER_REVIEW_SOURCE_DIR" \
  "$ORDER_REVIEW_PYTHON" -m order_review.sqlite_maintenance archive \
  --target "$CASE_FILE" --destination "$STAGING_DIR/order-review-data" \
  --limit "$CASE_BACKUP_INCLUDE"; then
  :
else
  status=$?
  DEGRADED=1
  if [[ "$status" != 3 ]]; then
    if [[ -d "$STAGING_DIR/order-review-data/sqlite" ]]; then
      mv "$STAGING_DIR/order-review-data/sqlite" "$STAGING_DIR/order-review-data/sqlite.incomplete"
    fi
    echo "SQLite 归档未完整生成，维护命令退出码 ${status}。" \
      > "$STAGING_DIR/order-review-data/ORDER_REVIEW_CASES_ARCHIVE_FAILED.txt"
  fi
  echo "[backup] warning: order-review SQLite archive degraded (exit $status)" >&2
fi

if [[ -f "$EVENT_FILE" ]]; then
  cp -p "$EVENT_FILE" "$STAGING_DIR/order-review-data/recommendation-events.jsonl"
  if ! PYTHONPATH="$ORDER_REVIEW_SOURCE_DIR" \
    "$ORDER_REVIEW_PYTHON" -m order_review.recommendation_event_audit \
    --path "$STAGING_DIR/order-review-data/recommendation-events.jsonl" >/dev/null; then
    sleep 0.1
    cp -p "$EVENT_FILE" "$STAGING_DIR/order-review-data/recommendation-events.jsonl"
  fi
  if ! PYTHONPATH="$ORDER_REVIEW_SOURCE_DIR" \
    "$ORDER_REVIEW_PYTHON" -m order_review.recommendation_event_audit \
    --path "$STAGING_DIR/order-review-data/recommendation-events.jsonl" >/dev/null; then
    DEGRADED=1
    mv \
      "$STAGING_DIR/order-review-data/recommendation-events.jsonl" \
      "$STAGING_DIR/order-review-data/recommendation-events.invalid.jsonl"
    {
      echo "ORDER_REVIEW_EVENTS_INVALID"
      echo "推荐事件 JSONL 未通过健康检查。"
      echo "原始故障文件：recommendation-events.invalid.jsonl"
    } > "$STAGING_DIR/order-review-data/ORDER_REVIEW_EVENTS_INVALID.txt"
    echo "[backup] warning: recommendation events failed validation" >&2
  fi
fi

TRIAL_FILE="$(dirname "$EVENT_FILE")/preferred-plan-trial.jsonl"
if [[ -f "$TRIAL_FILE" ]]; then
  trial_copy="$STAGING_DIR/order-review-data/preferred-plan-trial.jsonl"
  cp -p "$TRIAL_FILE" "$trial_copy"
  if ! PYTHONPATH="$ORDER_REVIEW_SOURCE_DIR" "$ORDER_REVIEW_PYTHON" -m order_review.preferred_trial --path "$trial_copy" >/dev/null; then
    cp -p "$TRIAL_FILE" "$trial_copy"
    if ! PYTHONPATH="$ORDER_REVIEW_SOURCE_DIR" "$ORDER_REVIEW_PYTHON" -m order_review.preferred_trial --path "$trial_copy" >/dev/null; then
      DEGRADED=1
      mv "$trial_copy" "$STAGING_DIR/order-review-data/preferred-plan-trial.invalid.jsonl"
      echo "[backup] warning: preferred-plan trial log failed validation" >&2
    fi
  fi
fi

cd "$BACKUP_SOURCE_DIR"

tar czf "$ARCHIVE_TEMP" \
  --exclude='node_modules' \
  --exclude='.git' \
  --exclude='_sandbox' \
  --exclude='_exports' \
  --exclude='backups' \
  --exclude='*.tar.gz' \
  --exclude='product-detect/datasets' \
  --exclude='product-detect/runs' \
  --exclude='product-detect/weights' \
  --exclude='douyin-workout/videos' \
  --exclude='douyin-workout/output' \
  . \
  -C "$STAGING_DIR" order-review-data

mv "$ARCHIVE_TEMP" "$BACKUP_FILE"

SIZE=$(ls -lh "$BACKUP_FILE" | awk '{print $5}')
echo "[backup] $(date '+%Y-%m-%d %H:%M'): $BACKUP_FILE ($SIZE)"

mkdir -p "$(dirname "$HEALTH_FILE")"
HEALTH_TEMP=$(mktemp "$(dirname "$HEALTH_FILE")/.order-review-health.XXXXXX")
if (( DEGRADED )); then
  HEALTH_STATUS="degraded"
else
  HEALTH_STATUS="healthy"
fi
{
  echo "status=$HEALTH_STATUS"
  echo "checkedAt=$(date '+%Y-%m-%d %H:%M:%S %z')"
  echo "archive=$BACKUP_FILE"
} > "$HEALTH_TEMP"
mv "$HEALTH_TEMP" "$HEALTH_FILE"
HEALTH_TEMP=""

if (( DEGRADED )); then
  echo "[backup] completed with degraded order-review data; previous archives kept; see $HEALTH_FILE" >&2
  exit 3
fi

shopt -s nullglob
backups=("$BACKUP_DIR"/workspace-*.tar.gz)
while (( ${#backups[@]} > BACKUP_KEEP )); do
  stale="${backups[0]}"
  rm -f "$stale"
  backups=("${backups[@]:1}")
done

echo "[backup] done, kept latest $BACKUP_KEEP archives"
