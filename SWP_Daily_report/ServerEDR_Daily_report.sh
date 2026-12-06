#!/bin/bash

set -e

export TZ=Asia/Seoul

BASE_DIR="/mnt/e/SWP_Daily_Report"
PYTHON="/usr/bin/python3"
REPORT_DATE="${1:-$(date +%F)}"

cd "$BASE_DIR"

"$PYTHON" SWP_daily_report.py --date "$REPORT_DATE"
"$PYTHON" report_sendTeams.py --date "$REPORT_DATE"