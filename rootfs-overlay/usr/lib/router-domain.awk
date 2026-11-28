function valid_domain(name,    labels, count, i) {
    if (length(name) > 253 || name !~ /[a-z]/) return 0
    count = split(name, labels, ".")
    if (count < 2) return 0
    for (i = 1; i <= count; i++)
        if (length(labels[i]) > 63 ||
            labels[i] !~ /^[a-z0-9]([a-z0-9-]*[a-z0-9])?$/) return 0
    return 1
}
