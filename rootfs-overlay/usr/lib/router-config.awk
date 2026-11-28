# Parse data only. The quotes and escapes in router.conf are a file format,
# never shell syntax. The form overlay replaces only the fields submitted.
function fail() { invalid = 1; exit 1 }
function allowed(key) {
    return key ~ /^(MODE|ADBLOCK_ENABLE|DNS_FORCE|UPLINK_SSID|UPLINK_PSK|AP_(SSID|PSK)|AP[25]G_(SSID|PSK|CHAN)|LAN_IP|VLAN_TV_(ENABLE|ID|IP|ISOLATE|WIFI)|WG_(ENABLE|PRIVKEY|ADDR|PEER_PUBKEY|PEER_ENDPOINT|VLAN_ONLY))$/
}
function store(key, value) {
    if (!allowed(key) || length(value) > 255 || value ~ /[[:cntrl:]]/) fail()
    values[key] = value
}
function unquote(s,    i, c, out) {
    if (length(s) < 2 || substr(s, 1, 1) != "\"" || substr(s, length(s)) != "\"") fail()
    for (i = 2; i < length(s); i++) {
        c = substr(s, i, 1)
        if (c == "\\") {
            if (++i >= length(s)) fail()
            c = substr(s, i, 1)
            if (c != "\\" && c != "\"") fail()
        } else if (c == "\"") fail()
        out = out c
    }
    return out
}
form != "" && FILENAME == form {
    if (++form_lines != 1 || length($0) != expected) fail()
    count = split($0, fields, "&")
    for (i = 1; i <= count; i++) {
        sep = index(fields[i], "=")
        if (!sep) fail()
        key = substr(fields[i], 1, sep - 1)
        if (submitted[key]++) fail()
        store(key, url_decode(substr(fields[i], sep + 1)))
    }
    next
}
{
    size += length($0) + 1
    if (size > 8192) fail()
    if ($0 ~ /^[[:blank:]]*(#|$)/) next
    sep = index($0, "=")
    if (!sep) fail()
    key = substr($0, 1, sep - 1)
    if (key in values) fail()
    store(key, unquote(substr($0, sep + 1)))
}
END {
    if (invalid || (form != "" && form_lines != 1)) exit 1
    if (!("ADBLOCK_ENABLE" in values)) values["ADBLOCK_ENABLE"] = "1"
    if (!("DNS_FORCE" in values)) values["DNS_FORCE"] = "1"
    for (key in values) {
        if (output == "public" && (key ~ /_PSK$/ || key == "WG_PRIVKEY")) continue
        if (output == "quoted") {
            printf "%s=\"", key
            value = values[key]
            for (i = 1; i <= length(value); i++) {
                c = substr(value, i, 1)
                if (c == "\\" || c == "\"") printf "\\"
                printf "%s", c
            }
            printf "\"\n"
        } else print key "=" values[key]
    }
}
