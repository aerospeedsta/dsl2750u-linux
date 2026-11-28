function fail() { invalid = 1; exit 1 }
function valid_host(host,    parts, i) {
    if (valid_domain(tolower(host))) return 1
    if (split(host, parts, ".") != 4) return 0
    for (i = 1; i <= 4; i++)
        if (parts[i] !~ /^(0|[1-9][0-9]?[0-9]?)$/ || parts[i] > 255) return 0
    return 1
}
{
    if (NR != 1 || length($0) != expected || $0 !~ /^url=[^&]+$/) fail()
    url = url_decode(substr($0, 5))
    if (length(url) > 1024 || url !~ /^http:\/\/[a-zA-Z0-9.-]+(:[0-9]+)?(\/[-a-zA-Z0-9._~\/!?$&'()*+,;=:@%]*)?$/)
        fail()
    authority = substr(url, 8)
    sub(/\/.*/, "", authority)
    count = split(authority, parts, ":")
    if (!valid_host(parts[1])) fail()
    if (count == 2 && (parts[2] !~ /^[1-9][0-9]*$/ || parts[2] > 65535)) fail()
    path = url
    while ((i = index(path, "%"))) {
        if (substr(path, i + 1, 2) !~ /^[a-fA-F0-9][a-fA-F0-9]$/) fail()
        path = substr(path, i + 3)
    }
}
END { if (invalid || NR != 1) exit 1; print url }
