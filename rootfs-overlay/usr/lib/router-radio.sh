# Locate the radios by driver. wlan numbering depends on probe order.
find_radios() {
    IF_AC600=
    IF_2G=
    for radio in /sys/class/net/wlan*; do
        [ -e "$radio" ] || continue
        case "$(readlink "$radio/device/driver")" in
            *rtw88*) IF_AC600="${radio##*/}" ;;
            *rtl8192ee*) IF_2G="${radio##*/}" ;;
        esac
    done
}
