#!/bin/zsh
# launchd 每天執行:記帳(main.py)+ 淨值表(networth.py)。輸出寫到 logs/,失敗跳 macOS 通知。
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/bin:/bin"
mkdir -p logs
log="logs/$(date +%Y-%m).log"
failed=()
for script in main.py networth.py; do
  echo "=== $(date '+%F %T') $script" >> "$log"
  uv run --no-project --with google-auth --with requests --with pyobjc-framework-Vision --with pyobjc-framework-Quartz python "$script" >> "$log" 2>&1 || failed+=("$script")
done
if (( ${#failed} )); then
  osascript -e "display notification \"${failed[*]} 有錯誤,看 $log\" with title \"自動記帳\""
fi
