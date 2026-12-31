// Adapt the Preview 1 imports to the operations used by portable_io.h.
#include <errno.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include <wasi/api.h>

#define G_IMPORT(name) __attribute__((import_module("wasi_snapshot_preview1"), import_name(#name)))
#define G_WASI(name) extern __typeof__(__wasi_##name) __wasi_##name G_IMPORT(name)
G_WASI(args_sizes_get);
G_WASI(args_get);
G_WASI(proc_exit);
G_WASI(clock_time_get);
G_WASI(fd_read);
G_WASI(fd_write);
G_WASI(fd_close);
G_WASI(fd_fdstat_get);
G_WASI(fd_filestat_get);
G_WASI(fd_prestat_get);
G_WASI(fd_prestat_dir_name);

// The raw ABI has explicit path lengths, unlike the C library declarations.
extern int g_path_open(int, uint32_t, const char *, size_t, uint32_t, uint64_t, uint64_t,
                       uint32_t, int *) G_IMPORT(path_open);
extern int g_path_stat(int, uint32_t, const char *, size_t, __wasi_filestat_t *)
    G_IMPORT(path_filestat_get);

static int g_arg_count;
static char **g_args;
#undef errno
static int g_errno;
#define errno g_errno
#define g_block_sigpipe() ((void)0)

_Noreturn void exit(int code) {
    __wasi_proc_exit((uint32_t)code);
}

ssize_t read(int fd, void *buf, size_t n) {
    __wasi_iovec_t v = {buf, n};
    size_t done;
    errno = __wasi_fd_read(fd, &v, 1, &done);
    return errno ? -1 : (ssize_t)done;
}

ssize_t write(int fd, const void *buf, size_t n) {
    __wasi_ciovec_t v = {buf, n};
    size_t done;
    errno = __wasi_fd_write(fd, &v, 1, &done);
    return errno ? -1 : (ssize_t)done;
}

int close(int fd) {
    return __wasi_fd_close(fd) ? -1 : 0;
}

static int g_clock(struct timespec *now) {
    uint64_t ns;
    if (__wasi_clock_time_get(__WASI_CLOCKID_MONOTONIC, 1, &ns)) return -1;
    now->tv_sec = ns / 1000000000;
    now->tv_nsec = ns % 1000000000;
    return 0;
}
#define clock_gettime(id, now) g_clock(now)

static const char *g_mount_name(const char *p) {
    for (;;) {
        if (*p == '/') ++p;
        else if (*p == '.' && p[1] == '/') p += 2;
        else return *p == '.' && !p[1] ? p + 1 : p;
    }
}

// Like wasi-libc, choose the longest preopened prefix on a component boundary.
// A preopen named "." or "/" covers the guest root, regardless of host paths.
static int g_preopen(const char **name) {
    const char *path = *name;
    while (*path == '/') ++path;
    size_t len = strlen(path), best = 0;
    int dir = -1;
    for (int fd = 3; ; ++fd) {
        __wasi_prestat_t pre;
        errno = __wasi_fd_prestat_get(fd, &pre);
        if (errno == __WASI_ERRNO_BADF) break;
        if (errno) return -1;
        if (pre.tag != __WASI_PREOPENTYPE_DIR) continue;
        char buf[4096];
        size_t n = pre.u.dir.pr_name_len;
        if (n >= sizeof buf) continue;
        errno = __wasi_fd_prestat_dir_name(fd, (uint8_t *)buf, n);
        if (errno) return -1;
        buf[n] = 0;
        const char *prefix = g_mount_name(buf);
        n = strlen(prefix);
        while (n && prefix[n - 1] == '/') --n;
        if (n < best || n > len || (n && path[n] && path[n] != '/')) continue;
        if (!memcmp(path, prefix, n)) {
            best = n;
            dir = fd;
        }
    }
    path += best;
    while (*path == '/') ++path;
    *name = *path ? path : ".";
    if (dir < 0) errno = ENOENT;
    return dir;
}

static int g_wasi_open(const char *name, int flags) {
    int dir = g_preopen(&name);
    if (dir < 0) return -1;
    int writing = flags & O_WRONLY;
    uint32_t create = writing ? __WASI_OFLAGS_CREAT | __WASI_OFLAGS_TRUNC : 0;
    uint64_t rights = writing ? __WASI_RIGHTS_FD_WRITE : __WASI_RIGHTS_FD_READ;
    if (!writing) {
        // File size is only a hint. A read-only preopen may deny metadata access.
        __wasi_fdstat_t info;
        errno = __wasi_fd_fdstat_get(dir, &info);
        if (errno) return -1;
        rights |= info.fs_rights_inheriting & __WASI_RIGHTS_FD_FILESTAT_GET;
    }
    int fd;
    errno = g_path_open(dir, __WASI_LOOKUPFLAGS_SYMLINK_FOLLOW, name, strlen(name),
                        create, rights, 0, 0, &fd);
    return errno ? -1 : fd;
}
#define open(name, flags, mode) ((void)(mode), g_wasi_open(name, flags))

int stat(const char *name, struct stat *info) {
    int dir = g_preopen(&name);
    if (dir < 0) return -1;
    __wasi_filestat_t data;
    errno = g_path_stat(dir, __WASI_LOOKUPFLAGS_SYMLINK_FOLLOW, name, strlen(name), &data);
    if (errno) return -1;
    info->st_dev = data.dev;
    info->st_ino = data.ino;
    return 0;
}

int fstat(int fd, struct stat *info) {
    __wasi_filestat_t data;
    if (__wasi_fd_filestat_get(fd, &data)) return -1;
    info->st_mode = data.filetype == __WASI_FILETYPE_REGULAR_FILE ? S_IFREG : 0;
    info->st_size = (off_t)data.size;
    return 0;
}
