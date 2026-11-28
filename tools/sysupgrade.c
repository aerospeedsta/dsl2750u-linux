/* SPDX-License-Identifier: GPL-2.0-only */
#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

enum {
    TAIL_SIZE = 160,
    FLASH_PAYLOAD_SIZE = 0x6a0000 - 0x030000,
    SHA256_HEX_SIZE = 64,
    KERNEL_OFFSET = 12,
    KERNEL_LENGTH = 16,
    ROOTFS_OFFSET = 20,
    ROOTFS_LENGTH = 24,
    PAYLOAD_CRC = 28,
    BOARD_ID = 56,
    PRODUCT = 104,
    IMAGE_LENGTH = 136,
    IMAGE_TYPE = 140,
    TAIL_VERSION = 144,
    FILE_CRC = 156,
};

static uint32_t crc_table[256];

static int fail(const char *message)
{
    fprintf(stderr, "sysupgrade: %s\n", message);
    return EXIT_FAILURE;
}

static uint32_t be32(const unsigned char *p)
{
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 |
           (uint32_t)p[2] << 8 | p[3];
}

static void crc_init(void)
{
    for (unsigned int i = 0; i < 256; i++) {
        uint32_t value = i;

        for (unsigned int bit = 0; bit < 8; bit++)
            value = (value >> 1) ^ ((value & 1) ? 0xedb88320U : 0);
        crc_table[i] = value;
    }
}

static uint32_t crc_update(uint32_t crc, const unsigned char *data, size_t size)
{
    while (size--)
        crc = (crc << 8) ^ crc_table[(crc >> 24) ^ *data++];
    return crc;
}

/* TBS appends the input length, least significant byte first. */
static uint32_t crc_finish(uint32_t crc, uint32_t length)
{
    while (length) {
        unsigned char byte = length;

        crc = crc_update(crc, &byte, 1);
        length >>= 8;
    }
    return ~crc;
}

static bool pread_all(int fd, void *buffer, size_t size, off_t offset)
{
    unsigned char *data = buffer;

    while (size) {
        ssize_t n = pread(fd, data, size, offset);

        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            return false;
        data += n;
        offset += n;
        size -= n;
    }
    return true;
}

static bool sha256_matches(int fd, const char *expected)
{
    /* BusyBox hashes the same open image on stdin, without reopening its path. */
    int output[2];
    if (pipe(output) < 0)
        return false;

    pid_t child = fork();
    if (child == 0) {
        close(output[0]);
        if (dup2(fd, STDIN_FILENO) < 0 || dup2(output[1], STDOUT_FILENO) < 0)
            _exit(127);
        close(output[1]);
        execl("/bin/sha256sum", "sha256sum", (char *)NULL);
        _exit(127);
    }

    close(output[1]);
    char digest[SHA256_HEX_SIZE + sizeof("  -\n")];
    size_t length = 0;
    if (child > 0) {
        while (length < sizeof(digest)) {
            ssize_t n = read(output[0], digest + length, sizeof(digest) - length);

            if (n < 0 && errno == EINTR)
                continue;
            if (n <= 0)
                break;
            length += n;
        }
    }
    close(output[0]);
    if (child < 0)
        return false;

    int status;
    pid_t waited;
    do {
        waited = waitpid(child, &status, 0);
    } while (waited < 0 && errno == EINTR);
    return waited == child && WIFEXITED(status) && WEXITSTATUS(status) == 0 &&
           length == sizeof(digest) - 1 &&
           !memcmp(digest + SHA256_HEX_SIZE, "  -\n", 4) &&
           !memcmp(digest, expected, SHA256_HEX_SIZE);
}

static int verify_image(int fd, const char *sha256)
{
    static unsigned char buffer[16384];
    static const unsigned char board[16] = "DSL-2750U";
    static const unsigned char product[32] = "RTL8676S";
    static const unsigned char version[12] = "TBSTLV01";
    unsigned char tail[TAIL_SIZE];
    struct stat st;

    if (fstat(fd, &st) < 0 || !S_ISREG(st.st_mode))
        return fail("expected a regular image file");
    if (st.st_size <= TAIL_SIZE || st.st_size > FLASH_PAYLOAD_SIZE + TAIL_SIZE)
        return fail("image size is outside the firmware partition limits");

    uint32_t payload = st.st_size - TAIL_SIZE;
    if (!pread_all(fd, tail, sizeof(tail), payload))
        return fail("could not read image tail");
    if (memcmp(tail + TAIL_VERSION, version, sizeof(version)) ||
        memcmp(tail + BOARD_ID, board, sizeof(board)) ||
        memcmp(tail + PRODUCT, product, sizeof(product)) ||
        be32(tail + IMAGE_TYPE) != 1)
        return fail("expected a DSL-2750U RTL8676S TBSTLV01 single image");
    if (be32(tail + IMAGE_LENGTH) != payload)
        return fail("payload length does not match the image size");

    uint32_t kernel = be32(tail + KERNEL_OFFSET);
    uint32_t kernel_size = be32(tail + KERNEL_LENGTH);
    uint32_t rootfs = be32(tail + ROOTFS_OFFSET);
    uint32_t rootfs_size = be32(tail + ROOTFS_LENGTH);
    if (!kernel_size || !rootfs_size || rootfs > payload || kernel > rootfs ||
        kernel_size > rootfs - kernel || rootfs_size > payload - rootfs)
        return fail("invalid kernel or rootfs bounds");

    crc_init();
    uint32_t crc = 0;
    for (uint32_t offset = 0; offset < payload;) {
        size_t size = payload - offset;

        if (size > sizeof(buffer))
            size = sizeof(buffer);
        if (!pread_all(fd, buffer, size, offset))
            return fail("could not read image payload");
        crc = crc_update(crc, buffer, size);
        offset += size;
    }
    if (crc_finish(crc, payload) != be32(tail + PAYLOAD_CRC))
        return fail("payload TBS CRC32 mismatch");
    crc = crc_update(crc, tail, FILE_CRC);
    if (crc_finish(crc, payload + FILE_CRC) != be32(tail + FILE_CRC))
        return fail("file TBS CRC32 mismatch");
    if (sha256 && !sha256_matches(fd, sha256))
        return fail("SHA-256 mismatch or hashing failed");

    puts("Firmware image verified.");
    return EXIT_SUCCESS;
}

int main(int argc, char **argv)
{
    bool check_only = false;
    const char *image = NULL;
    char sha256[SHA256_HEX_SIZE + 1] = "";

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--check-only") && !check_only) {
            check_only = true;
        } else if (!strcmp(argv[i], "--sha256") && !sha256[0] && i + 1 < argc) {
            const char *hex = argv[++i];
            if (strlen(hex) != SHA256_HEX_SIZE ||
                strspn(hex, "0123456789abcdefABCDEF") != SHA256_HEX_SIZE)
                return fail("SHA-256 must contain exactly 64 hexadecimal digits");
            for (size_t j = 0; j < SHA256_HEX_SIZE; j++)
                sha256[j] = hex[j] >= 'A' && hex[j] <= 'F' ? hex[j] + ('a' - 'A') : hex[j];
        } else if (!image && argv[i][0] != '-') {
            image = argv[i];
        } else {
            image = NULL;
            break;
        }
    }
    if (!image)
        return fail("usage: sysupgrade [--check-only] [--sha256 <64-hex>] <image.img>");
    if (!check_only)
        return fail("flashing is disabled: stock boot metadata is in protected mtd0");

    int fd = open(image, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0)
        return fail(strerror(errno));
    int result = verify_image(fd, sha256[0] ? sha256 : NULL);
    close(fd);
    return result;
}
