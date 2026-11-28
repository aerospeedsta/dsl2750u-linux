#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/syscall.h>
#include <unistd.h>

int main(int argc, char **argv)
{
	if (argc < 2) {
		fprintf(stderr, "usage: insmod MODULE.ko [params]\n");
		return 2;
	}
	int fd = open(argv[1], O_RDONLY | O_CLOEXEC);
	if (fd < 0) {
		perror(argv[1]);
		return 1;
	}
	const char *params = (argc >= 3) ? argv[2] : "";
	long rc = syscall(SYS_finit_module, fd, params, 0);
	close(fd);
	if (rc < 0) {
		perror("finit_module");
		return 1;
	}
	return 0;
}
