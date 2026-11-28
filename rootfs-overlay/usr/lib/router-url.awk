function url_decode(s,    out, i, c, hi, lo, n, digits) {
    digits = "0123456789abcdef"
    for (i = 1; i <= length(s); i++) {
        c = substr(s, i, 1)
        if (c == "+") c = " "
        else if (c == "%") {
            hi = index(digits, tolower(substr(s, i + 1, 1)))
            lo = index(digits, tolower(substr(s, i + 2, 1)))
            if (i + 2 > length(s) || !hi || !lo) fail()
            n = (hi - 1) * 16 + lo - 1
            if (n < 32 || n == 127) fail()
            c = sprintf("%c", n)
            i += 2
        }
        out = out c
    }
    return out
}
