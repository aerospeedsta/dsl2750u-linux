# Emit only canonical dnsmasq NXDOMAIN directives.
{
    bytes += length($0) + 1
    # Hosts conversion can expand a 512 KiB download by up to two bytes per rule.
    if (bytes > 536576) { oversized = 1; exit }
    sub(/\r$/, "")
    if ($0 ~ /^address=\/[a-z0-9.-]+\/$/) {
        domain = substr($0, 10, length($0) - 10)
    } else if ($0 ~ /^[ \t]*0[.]0[.]0[.]0[ \t]+[a-zA-Z0-9.-]+([ \t]+#.*)?[ \t]*$/) {
        domain = tolower($2)
    } else {
        next
    }
    if (valid_domain(domain) && !seen[domain]++) {
        print "address=/" domain "/"
        if (++count == 5000) exit
    }
}
END { if (!count || oversized) exit 1 }
