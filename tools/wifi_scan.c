#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>
#include <errno.h>
#include <net/if.h>
#include <sys/socket.h>
#include <linux/netlink.h>
#include <linux/genetlink.h>
#include <linux/nl80211.h>

static int nl_send_recv(int fd, void *msg, int len, void (*cb)(struct nlmsghdr *))
{
	struct sockaddr_nl sa = { .nl_family = AF_NETLINK };
	unsigned char buf[16384];
	uint32_t want_seq = ((struct nlmsghdr *)msg)->nlmsg_seq;
	int n;

	if (sendto(fd, msg, len, 0, (struct sockaddr *)&sa, sizeof(sa)) < 0)
		return -errno;

	for (;;) {
		n = recv(fd, buf, sizeof(buf), 0);
		if (n < 0)
			return -errno;
		struct nlmsghdr *nlh = (struct nlmsghdr *)buf;
		for (; NLMSG_OK(nlh, (unsigned int)n); nlh = NLMSG_NEXT(nlh, n)) {
			if (nlh->nlmsg_seq != want_seq)
				continue;
			if (nlh->nlmsg_type == NLMSG_DONE)
				return 0;
			if (nlh->nlmsg_type == NLMSG_ERROR) {
				struct nlmsgerr *err = NLMSG_DATA(nlh);
				return err->error;
			}
			if (cb)
				cb(nlh);
			if (!(nlh->nlmsg_flags & NLM_F_MULTI))
				return 0;
		}
	}
}

static struct nlattr *add_nla(struct nlmsghdr *nlh, int type, const void *data, int dlen)
{
	struct nlattr *nla = (struct nlattr *)((unsigned char *)nlh + NLMSG_ALIGN(nlh->nlmsg_len));
	nla->nla_type = type;
	nla->nla_len = NLA_HDRLEN + dlen;
	if (dlen && data)
		memcpy((unsigned char *)nla + NLA_HDRLEN, data, dlen);
	nlh->nlmsg_len = NLMSG_ALIGN(nlh->nlmsg_len) + NLA_ALIGN(nla->nla_len);
	return nla;
}

static uint16_t nl80211_id = 0;

static void parse_family(struct nlmsghdr *nlh)
{
	struct genlmsghdr *g = NLMSG_DATA(nlh);
	unsigned char *p = (unsigned char *)g + GENL_HDRLEN;
	int rem = nlh->nlmsg_len - NLMSG_HDRLEN - GENL_HDRLEN;
	while (rem >= (int)NLA_HDRLEN) {
		struct nlattr *a = (struct nlattr *)p;
		if (a->nla_len < NLA_HDRLEN || a->nla_len > rem) break;
		if (a->nla_type == CTRL_ATTR_FAMILY_ID && a->nla_len >= NLA_HDRLEN + 2)
			memcpy(&nl80211_id, p + NLA_HDRLEN, 2);
		int step = NLA_ALIGN(a->nla_len);
		p += step; rem -= step;
	}
}

static int bss_count = 0;

static void parse_bss(unsigned char *p, int rem)
{
	unsigned char bssid[6] = {0};
	int has_bssid = 0, freq = 0, sig_mbm = 0, has_sig = 0;
	char ssid[64] = "<hidden>";

	while (rem >= (int)NLA_HDRLEN) {
		struct nlattr *a = (struct nlattr *)p;
		if (a->nla_len < NLA_HDRLEN || a->nla_len > rem) break;
		unsigned char *v = p + NLA_HDRLEN;
		int vlen = a->nla_len - NLA_HDRLEN;
		int t = a->nla_type & NLA_TYPE_MASK;
		if (t == NL80211_BSS_BSSID && vlen >= 6) {
			memcpy(bssid, v, 6);
			has_bssid = 1;
		} else if (t == NL80211_BSS_FREQUENCY && vlen >= 4) {
			uint32_t f; memcpy(&f, v, 4); freq = (int)f;
		} else if (t == NL80211_BSS_SIGNAL_MBM && vlen >= 4) {
			int32_t s; memcpy(&s, v, 4); sig_mbm = (int)s; has_sig = 1;
		} else if (t == NL80211_BSS_INFORMATION_ELEMENTS) {
			int off = 0;
			while (off + 2 <= vlen) {
				uint8_t eid = v[off], elen = v[off + 1];
				if (off + 2 + elen > vlen) break;
				if (eid == 0 && elen > 0 && elen < sizeof(ssid)) {
					memcpy(ssid, v + off + 2, elen);
					ssid[elen] = 0;
				}
				off += 2 + elen;
			}
		}
		int step = NLA_ALIGN(a->nla_len);
		p += step; rem -= step;
	}
	if (has_bssid) {
		bss_count++;
		printf("BSS %02x:%02x:%02x:%02x:%02x:%02x  %4d MHz  %4d.%02d dBm  SSID=%s\n",
		       bssid[0], bssid[1], bssid[2], bssid[3], bssid[4], bssid[5],
		       freq, has_sig ? sig_mbm / 100 : 0, has_sig ? abs(sig_mbm % 100) : 0, ssid);
	}
}

static void parse_scan(struct nlmsghdr *nlh)
{
	struct genlmsghdr *g = NLMSG_DATA(nlh);
	unsigned char *p = (unsigned char *)g + GENL_HDRLEN;
	int rem = nlh->nlmsg_len - NLMSG_HDRLEN - GENL_HDRLEN;
	while (rem >= (int)NLA_HDRLEN) {
		struct nlattr *a = (struct nlattr *)p;
		if (a->nla_len < NLA_HDRLEN || a->nla_len > rem) break;
		int t = a->nla_type & NLA_TYPE_MASK;
		if (t == NL80211_ATTR_BSS)
			parse_bss(p + NLA_HDRLEN, a->nla_len - NLA_HDRLEN);
		int step = NLA_ALIGN(a->nla_len);
		p += step; rem -= step;
	}
}

int main(int argc, char **argv)
{
	const char *ifname = argc > 1 ? argv[1] : "wlan0";
	uint32_t ifidx = if_nametoindex(ifname);
	if (!ifidx) { perror(ifname); return 1; }

	int fd = socket(AF_NETLINK, SOCK_RAW, NETLINK_GENERIC);
	if (fd < 0) { perror("socket"); return 1; }
	struct sockaddr_nl sa = { .nl_family = AF_NETLINK };
	if (bind(fd, (struct sockaddr *)&sa, sizeof(sa)) < 0) { perror("bind"); return 1; }

	unsigned char buf[1024];
	memset(buf, 0, sizeof(buf));
	struct nlmsghdr *nlh = (struct nlmsghdr *)buf;
	struct genlmsghdr *g = (struct genlmsghdr *)(buf + NLMSG_HDRLEN);
	nlh->nlmsg_len = NLMSG_HDRLEN + GENL_HDRLEN;
	nlh->nlmsg_type = GENL_ID_CTRL;
	nlh->nlmsg_flags = NLM_F_REQUEST | NLM_F_ACK;
	nlh->nlmsg_seq = 1;
	g->cmd = CTRL_CMD_GETFAMILY;
	g->version = 1;
	add_nla(nlh, CTRL_ATTR_FAMILY_NAME, "nl80211", 8);
	int rc = nl_send_recv(fd, buf, nlh->nlmsg_len, parse_family);
	if (rc < 0 || !nl80211_id) {
		fprintf(stderr, "getfamily failed: %d (id=%u)\n", rc, nl80211_id);
		return 1;
	}

	/* Trigger active scan (empty SSID = wildcard probe) */
	memset(buf, 0, sizeof(buf));
	nlh->nlmsg_len = NLMSG_HDRLEN + GENL_HDRLEN;
	nlh->nlmsg_type = nl80211_id;
	nlh->nlmsg_flags = NLM_F_REQUEST | NLM_F_ACK;
	nlh->nlmsg_seq = 2;
	g->cmd = NL80211_CMD_TRIGGER_SCAN;
	add_nla(nlh, NL80211_ATTR_IFINDEX, &ifidx, 4);
	{
		struct nlattr *ssids = add_nla(nlh, NL80211_ATTR_SCAN_SSIDS | NLA_F_NESTED, NULL, 0);
		add_nla(nlh, 1, "", 0);
		ssids->nla_len = (unsigned char *)nlh + nlh->nlmsg_len - (unsigned char *)ssids;
	}
	rc = nl_send_recv(fd, buf, nlh->nlmsg_len, NULL);
	printf("trigger_scan rc=%d\n", rc);
	sleep(5);

	/* Dump scan results */
	memset(buf, 0, sizeof(buf));
	nlh->nlmsg_len = NLMSG_HDRLEN + GENL_HDRLEN;
	nlh->nlmsg_type = nl80211_id;
	nlh->nlmsg_flags = NLM_F_REQUEST | NLM_F_DUMP;
	nlh->nlmsg_seq = 3;
	g->cmd = NL80211_CMD_GET_SCAN;
	add_nla(nlh, NL80211_ATTR_IFINDEX, &ifidx, 4);
	rc = nl_send_recv(fd, buf, nlh->nlmsg_len, parse_scan);
	printf("get_scan rc=%d total_bss=%d\n", rc, bss_count);
	return 0;
}
