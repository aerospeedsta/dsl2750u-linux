#include <stdio.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <fcntl.h>

int main(int argc, char **argv)
{
	int i, rc = 0;
	for (i = 1; i < argc; i++) {
		if (syscall(__NR_delete_module, argv[i], O_NONBLOCK) != 0) {
			perror(argv[i]);
			rc = 1;
		}
	}
	return rc;
}
