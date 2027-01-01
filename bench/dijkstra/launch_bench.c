#define _GNU_SOURCE
#include <errno.h>
#include <spawn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern char **environ;

static uint64_t mono_ns(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
        perror("clock_gettime");
        exit(2);
    }
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

// Usage:
//   launch_bench spawn <prog> <graph> <src> <dst> <cp_interval>
//   launch_bench bench <prog> <graph> <src> <dst> <warmups> <runs> <mode>
int main(int argc, char **argv) {
    if (argc < 3) {
        fprintf(stderr, "usage: %s <spawn|bench> <prog> <args...>\n", argv[0]);
        return 2;
    }
    const char *mode = argv[1];
    char tbuf[32];
    uint64_t t_start = mono_ns();
    snprintf(tbuf, sizeof(tbuf), "%llu", (unsigned long long)t_start);

    char *child_argv[16];
    int n = 0;
    if (strcmp(mode, "spawn") == 0) {
        if (argc != 7) {
            fprintf(stderr, "usage: %s spawn <prog> <graph> <src> <dst> <cp_interval>\n", argv[0]);
            return 2;
        }
        child_argv[n++] = argv[2];
        child_argv[n++] = "spawn";
        child_argv[n++] = argv[3];
        child_argv[n++] = argv[4];
        child_argv[n++] = argv[5];
        child_argv[n++] = argv[6];
        child_argv[n++] = tbuf;
        child_argv[n] = NULL;
    } else if (strcmp(mode, "bench") == 0) {
        if (argc != 9) {
            fprintf(stderr, "usage: %s bench <prog> <graph> <src> <dst> <warmups> <runs> <warm|alloc>\n", argv[0]);
            return 2;
        }
        child_argv[n++] = argv[2];
        child_argv[n++] = "bench";
        child_argv[n++] = argv[3];
        child_argv[n++] = argv[4];
        child_argv[n++] = argv[5];
        child_argv[n++] = argv[6];
        child_argv[n++] = argv[7];
        child_argv[n++] = argv[8];
        child_argv[n] = NULL;
    } else {
        fprintf(stderr, "unknown mode: %s\n", mode);
        return 2;
    }

    pid_t pid;
    int rc = posix_spawn(&pid, argv[2], NULL, NULL, child_argv, environ);
    if (rc != 0) {
        fprintf(stderr, "posix_spawn failed: %s\n", strerror(rc));
        return 2;
    }
    int status = 0;
    struct rusage ru;
    memset(&ru, 0, sizeof(ru));
    while (wait4(pid, &status, 0, &ru) < 0) {
        if (errno != EINTR) {
            perror("wait4");
            return 2;
        }
    }
    uint64_t t_end = mono_ns();
    if (!WIFEXITED(status) || WEXITSTATUS(status) != 0) {
        fprintf(stderr, "child exited abnormally: status=%d\n", status);
        return 1;
    }
    printf("LAUNCH wall_ns=%llu maxrss_kib=%ld minflt=%ld t_spawn=%llu\n",
           (unsigned long long)(t_end - t_start),
           ru.ru_maxrss,
           ru.ru_minflt,
           (unsigned long long)t_start);
    return 0;
}
