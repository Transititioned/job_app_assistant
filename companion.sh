#!/usr/bin/env sh
# Runs JobFriend in the background for FormFriend. For other commands, add them: ./companion.sh pair
[ $# -eq 0 ] && set -- companion
exec "$(dirname "$0")/run.sh" "$@"
