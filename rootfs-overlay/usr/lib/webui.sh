export PATH=/sbin:/bin:/usr/sbin:/usr/bin
export LC_ALL=C
umask 077

sessions=/tmp/webui-sessions
queue=/tmp/router-cfg

headers() {
    printf 'Status: %s\r\nContent-Type: %s; charset=utf-8\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n' "$1" "${2:-text/plain}"
}
reply() {
    headers "$1"
    printf '\r\n%s\n' "$2"
    exit
}
session_id() {
    sid=$(printf '%s\n' "$HTTP_COOKIE" | awk -F';' '
        { for (i=1; i<=NF; i++) {
            sub(/^[[:blank:]]+/, "", $i)
            if ($i ~ /^sid=/) { token=substr($i, 5); count++ }
        } }
        END { if (count == 1) print token }
    ')
    [ "${#sid}" = 32 ] || return 1
    case "$sid" in *[!0-9a-f]*) return 1 ;; esac
    [ -f "$sessions/$sid" ] && [ ! -L "$sessions/$sid" ]
}
require_session() {
    session_id || reply '401 Unauthorized' 'Sign in to continue.'
}
require_post() {
    [ "$REQUEST_METHOD" = POST ] || {
        headers '405 Method Not Allowed'
        printf 'Allow: POST\r\n\r\n'
        exit
    }
}
require_form() {
    require_post
    [ "${CONTENT_TYPE%%;*}" = application/x-www-form-urlencoded ] ||
        reply '415 Unsupported Media Type' 'Expected URL-encoded form data.'
    case "$CONTENT_LENGTH" in
        ''|*[!0-9]*|0*|?????*) reply '400 Bad Request' 'Invalid form size.' ;;
    esac
    [ "$CONTENT_LENGTH" -le "$1" ] || reply '413 Content Too Large' 'Form is too large.'
}
lock_queue() {
    mkdir "$queue/cgi.lock" 2>/dev/null ||
        reply '409 Conflict' 'A configuration change or scan is in progress.'
    trap '[ -z "$work" ] || rm -f "$work/form" "$work/config" "$work/request" "$work/download"; [ -z "$work" ] || rmdir "$work"; rmdir "$queue/cgi.lock"' EXIT
    trap 'exit 1' HUP INT TERM
    if [ -e "$queue/apply.req" ] || [ -e "$queue/scan.req" ] || [ -e "$queue/adblock.req" ]; then
        reply '409 Conflict' 'A configuration change or scan is in progress.'
    fi
    work=$(mktemp -d "$queue/cgi.XXXXXX") ||
        reply '500 Internal Server Error' 'Could not allocate request files.'
    rm -f "$queue/$1.out" ||
        reply '500 Internal Server Error' 'Could not clear the previous result.'
}
submit_request() {
    kind=$1
    printf '%s' "$2" > "$work/request" &&
        mv -fT "$work/request" "$queue/$kind.req" ||
        reply '500 Internal Server Error' 'Could not queue the request.'
    remaining=25
    while [ -e "$queue/$kind.req" ] && [ "$remaining" -gt 0 ]; do
        sleep 1
        remaining=$((remaining - 1))
    done
    [ ! -e "$queue/$kind.req" ] ||
        reply '504 Gateway Timeout' 'The router is still processing the request.'
    read -r result < "$queue/$kind.out" ||
        reply '500 Internal Server Error' 'The router did not publish a result.'
}
