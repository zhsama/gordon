/*
 * Minimal single-shot process runner for upstream_bench.
 * Measures wall-clock duration with CLOCK_MONOTONIC_RAW around fork+execvp+wait4
 * and captures exact child peak RSS (ru_maxrss) plus page faults (ru_minflt/ru_majflt)
 * without Python's ~27 MiB fork RSS floor. Keeps default OS ASLR and privileges.
 */

#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/time.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static volatile sig_atomic_t g_timed_out = 0;

static void on_alarm(int sig) {
    (void)sig;
    g_timed_out = 1;
}

static long long elapsed_ns(const struct timespec *t0, const struct timespec *t1) {
    return (long long)(t1->tv_sec - t0->tv_sec) * 1000000000LL +
           (long long)(t1->tv_nsec - t0->tv_nsec);
}

int main(int argc, char **argv) {
    const char *cwd = NULL;
    const char *stdin_path = NULL;
    const char *stdout_path = NULL;
    const char *stderr_path = NULL;
    const char *metrics_path = NULL;
    long long timeout_ms = 120000;
    int cmd_idx = -1;

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--") == 0) {
            cmd_idx = i + 1;
            break;
        } else if (strcmp(argv[i], "--cwd") == 0 && i + 1 < argc) {
            cwd = argv[++i];
        } else if (strcmp(argv[i], "--stdin") == 0 && i + 1 < argc) {
            stdin_path = argv[++i];
        } else if (strcmp(argv[i], "--stdout") == 0 && i + 1 < argc) {
            stdout_path = argv[++i];
        } else if (strcmp(argv[i], "--stderr") == 0 && i + 1 < argc) {
            stderr_path = argv[++i];
        } else if (strcmp(argv[i], "--metrics") == 0 && i + 1 < argc) {
            metrics_path = argv[++i];
        } else if (strcmp(argv[i], "--timeout-ms") == 0 && i + 1 < argc) {
            timeout_ms = strtoll(argv[++i], NULL, 10);
        } else {
            fprintf(stderr, "exec_probe: unknown option: %s\n", argv[i]);
            return 2;
        }
    }

    if (cmd_idx < 0 || cmd_idx >= argc || !stdout_path || !stderr_path || !metrics_path) {
        fprintf(stderr, "exec_probe: missing required options or command\n");
        return 2;
    }

    int fd_metrics = open(metrics_path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
    if (fd_metrics < 0) {
        perror("exec_probe: open metrics");
        return 2;
    }

    const char *in_target = (stdin_path && stdin_path[0] != '\0') ? stdin_path : "/dev/null";
    int fd_in = open(in_target, O_RDONLY | O_CLOEXEC);
    if (fd_in < 0) {
        perror("exec_probe: open stdin");
        close(fd_metrics);
        return 2;
    }
    int fd_out = open(stdout_path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
    if (fd_out < 0) {
        perror("exec_probe: open stdout");
        close(fd_in);
        close(fd_metrics);
        return 2;
    }
    int fd_err = open(stderr_path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
    if (fd_err < 0) {
        perror("exec_probe: open stderr");
        close(fd_in);
        close(fd_out);
        close(fd_metrics);
        return 2;
    }

    if (cwd && cwd[0] != '\0') {
        if (chdir(cwd) != 0) {
            perror("exec_probe: chdir");
            close(fd_in);
            close(fd_out);
            close(fd_err);
            close(fd_metrics);
            return 2;
        }
    }

    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = on_alarm;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0; /* No SA_RESTART so wait4 returns EINTR on timeout */
    if (sigaction(SIGALRM, &sa, NULL) != 0) {
        perror("exec_probe: sigaction");
        return 2;
    }

    struct timespec t0, t1;
    clock_gettime(CLOCK_MONOTONIC_RAW, &t0);
    pid_t pid = fork();
    if (pid < 0) {
        perror("exec_probe: fork");
        return 2;
    }
    if (pid == 0) {
        setpgid(0, 0);
        if (dup2(fd_in, STDIN_FILENO) < 0) _exit(126);
        if (dup2(fd_out, STDOUT_FILENO) < 0) _exit(126);
        if (dup2(fd_err, STDERR_FILENO) < 0) _exit(126);
        execvp(argv[cmd_idx], &argv[cmd_idx]);
        int err = errno;
        dprintf(STDERR_FILENO, "exec_probe: execvp failed (%s): %s\n", argv[cmd_idx], strerror(err));
        _exit(127);
    }

    setpgid(pid, pid);
    close(fd_in);
    close(fd_out);
    close(fd_err);

    /* Arm periodic timer strictly AFTER fork so SIGALRM cannot fire pre-wait4 and hang. */
    struct itimerval it;
    memset(&it, 0, sizeof(it));
    if (timeout_ms > 0) {
        it.it_value.tv_sec = timeout_ms / 1000;
        it.it_value.tv_usec = (timeout_ms % 1000) * 1000;
        it.it_interval.tv_sec = 0;
        it.it_interval.tv_usec = 50000; /* 50ms periodic re-alarm prevents missed-EINTR hang */
        setitimer(ITIMER_REAL, &it, NULL);
    }

    int status = 0;
    struct rusage ru;
    memset(&ru, 0, sizeof(ru));
    int killed = 0;

    for (;;) {
        if (g_timed_out && !killed) {
            killed = 1;
            kill(-pid, SIGKILL);
            kill(pid, SIGKILL);
        }
        pid_t r = wait4(pid, &status, 0, &ru);
        if (r == pid) {
            break;
        }
        if (r < 0 && errno == EINTR) {
            continue;
        }
        perror("exec_probe: wait4");
        return 2;
    }

    clock_gettime(CLOCK_MONOTONIC_RAW, &t1);
    memset(&it, 0, sizeof(it));
    setitimer(ITIMER_REAL, &it, NULL);

    int exit_code = -1;
    int term_sig = 0;
    if (WIFEXITED(status)) {
        exit_code = WEXITSTATUS(status);
    } else if (WIFSIGNALED(status)) {
        term_sig = WTERMSIG(status);
        exit_code = -term_sig;
    }

    long long wall = elapsed_ns(&t0, &t1);
    double utime_s = (double)ru.ru_utime.tv_sec + (double)ru.ru_utime.tv_usec / 1e6;
    double stime_s = (double)ru.ru_stime.tv_sec + (double)ru.ru_stime.tv_usec / 1e6;

    dprintf(
        fd_metrics,
        "{\"wall_ns\":%lld,\"exit_code\":%d,\"signal\":%d,\"timed_out\":%s,"
        "\"maxrss_kib\":%ld,\"minflt\":%ld,\"majflt\":%ld,"
        "\"utime_s\":%.6f,\"stime_s\":%.6f}\n",
        wall,
        exit_code,
        term_sig,
        killed ? "true" : "false",
        ru.ru_maxrss,
        ru.ru_minflt,
        ru.ru_majflt,
        utime_s,
        stime_s
    );
    close(fd_metrics);
    return 0;
}
