function fail() { invalid = 1; exit 1 }
NR != 1 || length($0) != expected { fail() }
{
    if (split($0, fields, "&") != 2) fail()
    for (i = 1; i <= 2; i++) {
        sep = index(fields[i], "=")
        if (!sep) fail()
        key = substr(fields[i], 1, sep - 1)
        if ((key != "username" && key != "password") || key in credentials) fail()
        credentials[key] = url_decode(substr(fields[i], sep + 1))
        if (credentials[key] ~ /[[:cntrl:]]/) fail()
    }
}
END {
    if (invalid || NR != 1 || credentials["username"] != user) exit 1
    printf "%s", credentials["password"]
}
