#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef unsigned char Bytef;
#include "LzmaDecode.h"
extern int uncompressLZMA(Bytef *ptrDest, Bytef *ptrSrc);
int main(int argc, char **argv) {
    if (argc != 3) return 2;
    FILE *fc = fopen(argv[1], "rb"), *fr = fopen(argv[2], "rb");
    if (!fc || !fr) return 3;
    fseek(fc, 0, SEEK_END); size_t cn = ftell(fc); fseek(fc, 0, SEEK_SET);
    fseek(fr, 0, SEEK_END); size_t rn = ftell(fr); fseek(fr, 0, SEEK_SET);
    unsigned char *comp = malloc(cn + 4096), *raw = malloc(rn), *out = calloc(1, rn + 65536);
    if (!comp || !raw || !out) return 4;
    if (fread(comp, 1, cn, fc) != cn || fread(raw, 1, rn, fr) != rn) return 5;
    int rc = uncompressLZMA(out, comp);
    printf("vendor uncompressLZMA rc=%d (0=OK), raw_match=%d (%zu bytes)\n", rc, memcmp(out, raw, rn) == 0, rn);
    return (rc == 0 && memcmp(out, raw, rn) == 0) ? 0 : 1;
}
