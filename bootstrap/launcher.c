#include <asm/errno.h>
#include <asm/signal.h>
#include <asm/stat.h>
#include <asm/unistd.h>
#include <linux/stat.h>
#include <dirent.h>
#include <linux/fcntl.h>
#include <linux/fs.h>
#include <linux/limits.h>
#include <linux/mman.h>
#include <linux/resource.h>
#include <linux/sysinfo.h>
#include <linux/utsname.h>
#include <sys/wait.h>
#include <unistd.h>

// At Linux x86-64 entry, the 16-byte aligned stack starts with argc, argv and envp.
__asm__(".global _start\n"
        "_start:\n"
        "mov (%rsp), %rdi\n"
        "lea 8(%rsp), %rsi\n"
        "call launch");

static long syscall6(long number, long a, long b, long c, long d, long e, long f) {
    register long r8 __asm__("r8") = e;
    register long r9 __asm__("r9") = f;
    register long r10 __asm__("r10") = d;
    __asm__ volatile("syscall" : "+a"(number) : "D"(a), "S"(b), "d"(c), "r"(r10), "r"(r8), "r"(r9)
                     : "rcx", "r11", "cc", "memory");
    return number;
}

#define call6(name, a, b, c, d, e, f) \
    syscall6(__NR_##name, (long)(a), (long)(b), (long)(c), (long)(d), (long)(e), (long)(f))
#define call5(name, a, b, c, d, e) call6(name, a, b, c, d, e, 0)
#define call4(name, a, b, c, d) call5(name, a, b, c, d, 0)
#define call(name, a, b, c) call4(name, a, b, c, 0)

static long length(const char *s) {
    long n = 0;
    while (s[n]) n++;
    return n;
}

static char *after(char *s, const char *prefix) {
    while (*prefix) {
        if (*s++ != *prefix++) return 0;
    }
    return s;
}

static int equal(char *s, const char *word) {
    char *end = after(s, word);
    return end && !*end;
}

static void print(const char *s) {
    long left = length(s);
    while (left) {
        long n = call(write, 2, s, left);
        if (n <= 0) break;
        left -= n;
        s += n;
    }
}

static _Noreturn void finish(int status) {
    call(exit, status, 0, 0);
    __builtin_unreachable();
}

static _Noreturn void reject(const char *message, const char *file) {
    print("error: ");
    print(message);
    print(file);
    print("\n");
    finish(1);
}

static char *decimal(char *end, long n) {
    *--end = 0;
    do {
        *--end = '0' + n % 10;
        n /= 10;
    } while (n);
    return end;
}

static void print_error(const char *path, long error) {
    print(path);
    print(": ");
    switch (-error) {
        case ENOENT: print("No such file or directory"); break;
        case EPERM: print("Operation not permitted"); break;
        case EEXIST: print("File exists"); break;
        case EACCES: print("Permission denied"); break;
        case EBUSY: print("Device or resource busy"); break;
        case EISDIR: print("Is a directory"); break;
        case ENOEXEC: print("Exec format error"); break;
        case ENAMETOOLONG: print("File name too long"); break;
        case E2BIG: print("Argument list too long"); break;
        case ENOTDIR: print("Not a directory"); break;
        case ELOOP: print("Too many levels of symbolic links"); break;
        default: {
            char digits[sizeof "4095"];  // Linux returns syscall errors in [-4095, -1].
            print("errno ");
            print(decimal(digits + sizeof digits, -error));
        }
    }
    print("\n");
}

static _Noreturn void fail(const char *path, long error) {
    print_error(path, error);
    finish(1);
}

static char *copy_string(char *out, const char *s) {
    while (*s) *out++ = *s++;
    *out = 0;
    return out;
}

static void join(char *out, const char *dir, long n, const char *name) {
    if (n + length(name) >= PATH_MAX) fail(name, -ENAMETOOLONG);
    for (long i = 0; i < n; i++) out[i] = dir[i];
    copy_string(out + n, name);
}

static long resolved(long fd, char *out) {
    char link[sizeof "/proc/self/fd/2147483647"], digits[sizeof "2147483647"];
    copy_string(copy_string(link, "/proc/self/fd/"), decimal(digits + sizeof digits, fd));
    long n = call(readlink, link, out, PATH_MAX);
    if (n == PATH_MAX) return -ENAMETOOLONG;
    if (n >= 0) out[n] = 0;
    return n;
}

static long canonical(const char *path, char *out, int flags) {
    // Let the kernel resolve parent symlinks and ".." in the caller's cwd.
    long fd = call(open, path, O_PATH | flags, 0);
    if (fd < 0) return fd;
    long n = resolved(fd, out);
    call(close, fd, 0, 0);
    return n;
}

static char *variable(char **env, const char *key) {
    for (; *env; env++) {
        char *value = after(*env, key);
        if (value) return value;
    }
    return 0;
}

#define SCRATCH "gordon-0000000000000000"

static long make_directory(long parent, char *path, char *name) {
    copy_string(name, SCRATCH);
    long r;
    do {
        unsigned long bits;
        r = call(getrandom, &bits, sizeof bits, 0);
        if (r != sizeof bits) fail("getrandom", r < 0 ? r : -EIO);
        for (char *digit = name + sizeof "gordon-" - 1; *digit; digit++) {
            *digit = "0123456789abcdef"[bits & 15];
            bits >>= 4;
        }
        r = call(mkdirat, parent, path, 0700);
    } while (r == -EEXIST);
    return r;
}

static char *temporary(char *path, char **env) {
    const char *dirs[] = {variable(env, "TMPDIR="), variable(env, "TEMP="), variable(env, "TMP="),
                          "/tmp", "/var/tmp", "/usr/tmp", "."};
    for (unsigned i = 0; i < sizeof dirs / sizeof *dirs; i++) {
        if (!dirs[i] || !*dirs[i]) continue;
        long n = canonical(dirs[i], path, O_DIRECTORY);
        if (n < 0 || n + sizeof SCRATCH + sizeof "/main" > PATH_MAX) continue;
        if (n > 1) path[n++] = '/';
        if (!make_directory(AT_FDCWD, path, path + n)) return path + n + sizeof SCRATCH - 1;
    }
    reject("No usable temporary directory", "");
}

// A killed compiler can leave its staging file. Never follow links during cleanup.
static void empty_directory(long fd) {
    _Alignas(struct dirent) char buf[1024];
    long n;
    while ((n = call(getdents64, fd, buf, sizeof buf)) > 0) {
        for (long i = 0; i < n;) {
            struct dirent *entry = (struct dirent *)(buf + i);
            i += entry->d_reclen;
            char *name = entry->d_name;
            if (equal(name, ".") || equal(name, "..")) continue;
            if (call(unlinkat, fd, name, 0) == -EISDIR) {
                long sub = call(openat, fd, name, O_DIRECTORY | O_NOFOLLOW);
                if (sub >= 0) empty_directory(sub);
                call(unlinkat, fd, name, AT_REMOVEDIR);
            }
        }
    }
    call(close, fd, 0, 0);
}

#define bit(sig) (1UL << ((sig) - 1))
static const sigset_t signals = bit(SIGCHLD) | bit(SIGINT) | bit(SIGTERM) | bit(SIGHUP) | bit(SIGQUIT);

static sigset_t block_signals(void) {
    sigset_t original;
    static const struct sigaction action = {.sa_handler = SIG_DFL};
    long r = call4(rt_sigaction, SIGCHLD, &action, 0, sizeof signals);
    if (r < 0) fail("sigaction", r);
    r = call4(rt_sigprocmask, SIG_BLOCK, &signals, &original, sizeof signals);
    if (r < 0) fail("sigprocmask", r);
    return original;
}

static long execute(char **args, char **env, sigset_t *original) {
    long pid = call(fork, 0, 0, 0);
    if (pid < 0) return pid;
    if (!pid) {
        call4(rt_sigprocmask, SIG_SETMASK, original, 0, sizeof *original);
#ifdef __NR_close_range
        call(close_range, 3, ~0U, 0);
#endif
        fail(args[0], call(execve, args[0], args, env));
    }

    // Wait synchronously so an interrupt cannot race with fork or skip cleanup.
    int status;
    for (;;) {
        long sig = call4(rt_sigtimedwait, &signals, 0, 0, sizeof signals);
        if (sig > 0 && sig != SIGCHLD) {
            call(kill, pid, sig, 0);
            continue;
        }
        long r = call4(wait4, pid, &status, sig < 0 ? 0 : WNOHANG, 0);
        if (r == pid) return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
        if (r < 0 && r != -EINTR) return r;
    }
}

static int source_arg(char *file) {
    long n = length(file);
    return *file != '-' && n >= 3 && equal(file + n - 3, ".gd");
}

static int needs_cli(char **args) {
    for (; *args; args++) {
        char *arg = *args, *tail;
        if (*arg != '-') continue;
        if (after(arg, "--target") || after(arg, "--backend") || after(arg, "--emit-") ||
            after(arg, "--workers") || after(arg, "--link") ||
            after(arg, "--debug") || after(arg, "-g") || equal(arg, "--locked") ||
            equal(arg, "--workspace") || after(arg, "--package") ||
            ((tail = after(arg, "-o")) && *tail) || after(arg, "--entry=") ||
            equal(arg, "--") || equal(arg, "-h") || equal(arg, "--help") ||
            equal(arg, "--version"))
            return 1;
    }
    return 0;
}

static int direct_args(char **args, int check) {
    int phase = 0, seen_output = 0, seen_entry = 0;
    for (; *args; args++) {
        char *arg = *args;
        if (source_arg(arg)) {
            if (phase == 2) return 0;
            phase = 1;
            continue;
        }
        if (phase == 1) phase = 2;
        if (equal(arg, "-o")) {
            char *value = *++args;
            if (seen_output || !value || !*value || *value == '-') return 0;
            seen_output = 1;
        } else if (equal(arg, "--entry")) {
            char *value = *++args;
            if (seen_entry || !value || !*value || *value == '-') return 0;
            seen_entry = 1;
        } else if (equal(arg, "--scalar") || equal(arg, "--sse2") || equal(arg, "--avx2") ||
                   equal(arg, "--stats") || (check && equal(arg, "--lib"))) {
            continue;
        } else return 0;
    }
    return phase > 0;
}

// Compare bytes as well as Build's revision tuple, even on coarse timestamp filesystems.
// Hold all inputs in one private anonymous arena bounded by a 16 MiB combined cap,
// system RAM, and RLIMIT_AS (keeping concurrent parent+child RSS below Python and
// bounding anonymous RAM inside containers where sysinfo ignores memory.max);
// larger, over-limit, or unmappable inputs fall back to the CLI's streaming fingerprint.
struct input {
    struct stat st;
    unsigned char *data;
    unsigned long size;
    char *path;
};

static unsigned long snapshot_budget(void) {
    unsigned long budget = 16UL << 20;
    struct sysinfo info;
    if (!call(sysinfo, &info, 0, 0) && info.mem_unit) {
        unsigned long ram = info.totalram;
        ram = ram <= ~0UL / info.mem_unit ? ram * info.mem_unit : ~0UL;
        if (ram / 16 < budget) budget = ram / 16;
    }
    struct rlimit64 rl;
    if (!call4(prlimit64, 0, RLIMIT_AS, 0, &rl) && rl.rlim_cur != RLIM64_INFINITY &&
        rl.rlim_cur / 4 < budget)
        budget = rl.rlim_cur / 4;
    return budget;
}

static int same_inode(const struct stat *a, const struct stat *b) {
    return a->st_dev == b->st_dev && a->st_ino == b->st_ino;
}

static int same_existing(const struct stat *a, const struct stat *b) {
    return S_ISREG(a->st_mode) && a->st_nlink == 1 && same_inode(a, b) &&
           a->st_mode == b->st_mode && a->st_size == b->st_size &&
           a->st_ctime == b->st_ctime && a->st_ctime_nsec == b->st_ctime_nsec &&
           a->st_mtime == b->st_mtime && a->st_mtime_nsec == b->st_mtime_nsec;
}

static int unchanged(char *path, struct input *saved) {
    struct stat st;
    return !call(lstat, path, &st, 0) && st.st_dev == saved->st.st_dev && st.st_ino == saved->st.st_ino &&
           st.st_ctime == saved->st.st_ctime && st.st_ctime_nsec == saved->st.st_ctime_nsec;
}

static int probe_input(char *path, struct input *item, unsigned long *left, int existing, const struct stat *old) {
    struct stat *st = &item->st;
    item->data = 0;
    item->size = 0;
    if (call(lstat, path, st, 0) || !S_ISREG(st->st_mode) || st->st_nlink != 1 ||
        st->st_size < 0 || (unsigned long)st->st_size > *left ||
        (existing && same_inode(old, st))) return 0;
    item->size = (unsigned long)st->st_size;
    *left -= item->size;
    return 1;
}

static void *alloc_anon(unsigned long bytes, int dontfork) {
    if (!bytes) return 0;
    long mapped = call6(mmap, 0, bytes, PROT_READ | PROT_WRITE,
                        MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (!mapped || (unsigned long)mapped > (unsigned long)-4096UL) return 0;
    if (dontfork) call(madvise, (void *)mapped, bytes, MADV_DONTFORK);
    return (void *)mapped;
}

static int load_input(char *path, struct input *item, unsigned char *dst) {
    long fd = call(open, path, O_NOFOLLOW | O_NONBLOCK | O_NOCTTY, 0);
    if (fd < 0) return 0;
    struct stat fst;
    char real[PATH_MAX];
    unsigned long size = item->size;
    int ok = !call(fstat, fd, &fst, 0) && S_ISREG(fst.st_mode) && fst.st_nlink == 1 &&
             same_inode(&fst, &item->st) && fst.st_size >= 0 && (unsigned long)fst.st_size == size &&
             resolved(fd, real) > 0 && equal(path, real);
    if (ok && size) {
        if (!dst) ok = 0;
        else {
            item->data = dst;
            unsigned long pos = 0;
            while (pos < size) {
                long n = call(read, fd, dst + pos, size - pos);
                if (n == -EINTR) continue;
                if (n <= 0) { ok = 0; break; }
                pos += (unsigned long)n;
            }
        }
    }
    if (ok) {
        unsigned char extra;
        long n;
        do n = call(read, fd, &extra, 1); while (n == -EINTR);
        if (n != 0) ok = 0;
    }
    call(close, fd, 0, 0);
    return ok && unchanged(path, item);
}

static int same_bytes(const unsigned char *a, const unsigned char *b, unsigned long n) {
    unsigned long i = 0;
    for (; i + sizeof(unsigned long) <= n; i += sizeof(unsigned long)) {
        unsigned long x, y;
        __builtin_memcpy(&x, a + i, sizeof x);
        __builtin_memcpy(&y, b + i, sizeof y);
        if (x != y) return 0;
    }
    for (; i < n; i++)
        if (a[i] != b[i]) return 0;
    return 1;
}

static int matches(char *path, struct input *saved) {
    static unsigned char chunk[16384];
    struct stat st;
    if (call(lstat, path, &st, 0) || !S_ISREG(st.st_mode) || st.st_nlink != 1 ||
        st.st_size < 0 || (unsigned long)st.st_size != saved->size) return 0;
    long fd = call(open, path, O_NOFOLLOW | O_NONBLOCK | O_NOCTTY, 0);
    if (fd < 0) return 0;
    char real[PATH_MAX];
    int ok = resolved(fd, real) > 0 && equal(path, real);
    unsigned long pos = 0;
    while (ok) {
        long n = call(read, fd, chunk, sizeof chunk);
        if (n == -EINTR) continue;
        if (n < 0) { ok = 0; break; }
        if (n == 0) break;
        if ((unsigned long)n > saved->size - pos || !saved->data ||
            !same_bytes(chunk, saved->data + pos, (unsigned long)n)) {
            ok = 0;
            break;
        }
        pos += (unsigned long)n;
    }
    call(close, fd, 0, 0);
    return ok && pos == saved->size && unchanged(path, saved);
}

static long resolve_cwd(char *cwd, long *cwd_len) {
    if (*cwd_len > 0) return *cwd_len;
    long n = call(getcwd, cwd, PATH_MAX, 0) - 1;
    if (n <= 0 || *cwd != '/') return -1;
    *cwd_len = n;
    return n;
}

// Accept only unambiguous spellings. Check managed paths against the whole absolute path.
static char *absolute_from(const char *path, char *out, char *cwd, long *cwd_len) {
    if (*path != '/') {
        long n = resolve_cwd(cwd, cwd_len);
        if (n < 0 || n + (n > 1 ? 1 : 0) + length(path) >= PATH_MAX) return 0;
        char *p = copy_string(out, cwd);
        if (n > 1) *p++ = '/';
        copy_string(p, path);
    } else {
        if (length(path) >= PATH_MAX) return 0;
        copy_string(out, path);
    }
    char *base = out;
    for (char *p = out; *p; p++) {
        if (*p != '/') continue;
        if (p[1] == '/') return 0;
        char *end = after(p, "/target/gordon");
        if (!end) end = after(p, "/target/gordan");
        if (end && (!*end || *end == '/')) return 0;
        base = p + 1;
    }
    return base;
}

enum {
    BUILD_DEBUG = 1,
    BUILD_STATS = 2,
    BUILD_SCALAR = 4,
    BUILD_SSE2 = 8,
    BUILD_AVX2 = 16,
    MAX_MULTI_FILES = 512,
};

// Ensure enough free descriptor slots exist alongside dest for stage and post-build matches().
static int has_spare_fds(long fd) {
    long a = call(dup, fd, 0, 0);
    if (a < 0) return 0;
    long b = call(dup, fd, 0, 0);
    if (b >= 0) call(close, b, 0, 0);
    call(close, a, 0, 0);
    return b >= 0;
}

static void compile_new(char *native, char **files, long nfiles, char *output, char *emit,
                        char *executable, int flags, int raw, char **env) {
    char dir[PATH_MAX], exe[PATH_MAX], real[PATH_MAX], cwd[PATH_MAX];
    long cwd_len = 0;
    char *name = absolute_from(output, dir, cwd, &cwd_len);
    struct stat st, old, self_st;
    if (nfiles < 1 || nfiles > MAX_MULTI_FILES || !name || !*name || length(name) > NAME_MAX ||
        equal(name, ".") || equal(name, "..") ||
        source_arg(dir) || equal(name, "gordon.toml") || equal(name, "gordon.lock") ||
        equal(name, "gordan.toml") || equal(name, "gordan.lock") ||
        !absolute_from(native, exe, cwd, &cwd_len)) return;
    name[-1] = 0;
    char *parent = *dir ? dir : "/";

    unsigned long path_bytes = 0;
    for (long i = 0; i < nfiles; i++) {
        long plen = length(files[i]);
        long prefix = 0;
        if (files[i][0] != '/') {
            long n = resolve_cwd(cwd, &cwd_len);
            if (n < 0) return;
            prefix = n > 1 ? n + 1 : n;
        }
        if (prefix + plen >= PATH_MAX) return;
        path_bytes += (unsigned long)(prefix + plen + 1);
    }

    char *path_buf = 0;
    struct input *inputs = 0;
    unsigned char *arena = 0;
    unsigned long inputs_bytes = (unsigned long)nfiles * sizeof(struct input);
    unsigned long arena_bytes = 0;
    long dest = -1;

    path_buf = alloc_anon(path_bytes, 0);
    if (!path_buf) return;
    inputs = alloc_anon(inputs_bytes, 1);
    if (!inputs) goto fallback;

    char *pcur = path_buf;
    for (long i = 0; i < nfiles; i++) {
        char *base = absolute_from(files[i], pcur, cwd, &cwd_len);
        if (!base || equal(base, ".gd")) goto fallback;
        inputs[i].path = pcur;
        pcur += length(pcur) + 1;
    }

    dest = call(open, parent, O_PATH | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (dest < 3 || resolved(dest, real) < 0 || !equal(parent, real) ||
        call(access, parent, W_OK | X_OK, 0) || call(access, exe, X_OK, 0) ||
        !has_spare_fds(dest)) goto fallback;
    long probe = call4(newfstatat, dest, name, &old, AT_SYMLINK_NOFOLLOW);
    int existing = 0;
    if (probe == 0) {
        if (!S_ISREG(old.st_mode) || old.st_nlink != 1 ||
            call(stat, "/proc/self/exe", &self_st, 0) || same_inode(&old, &self_st)) goto fallback;
        existing = 1;
    } else if (probe != -ENOENT) goto fallback;

    // Use the launcher's descriptor even when a compiler wrapper closes inherited fds.
    char path[sizeof "/proc/2147483647/fd/2147483647/" + NAME_MAX], digits[sizeof "2147483647"];
    char *pid = copy_string(path, "/proc/");
    long n = call(readlink, "/proc/self", pid, sizeof digits);
    if (n < 1 || n >= (long)sizeof digits) goto fallback;

    struct input compiler;
    compiler.path = exe;
    unsigned long budget = snapshot_budget();
    unsigned long left = budget;
    if (!probe_input(exe, &compiler, &left, existing, &old)) goto fallback;
    for (long i = 0; i < nfiles; i++) {
        if (!probe_input(inputs[i].path, &inputs[i], &left, existing, &old)) goto fallback;
    }
    arena_bytes = budget - left;
    if (arena_bytes) {
        arena = alloc_anon(arena_bytes, 1);
        if (!arena) goto fallback;
    }
    unsigned long aoff = 0;
    if (!load_input(exe, &compiler, compiler.size ? arena + aoff : 0)) goto fallback;
    aoff += compiler.size;
    for (long i = 0; i < nfiles; i++) {
        if (!load_input(inputs[i].path, &inputs[i], inputs[i].size ? arena + aoff : 0)) goto fallback;
        aoff += inputs[i].size;
    }

    sigset_t original = block_signals();
    char tmp[sizeof SCRATCH];
    long r = make_directory(dest, tmp, tmp);
    if (r < 0) fail(parent, r);
    long stage = call(openat, dest, tmp, O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (stage < 0) {
        call(unlinkat, dest, tmp, AT_REMOVEDIR);
        fail(parent, stage);
    }

    // Pin both directories across compilation. Never follow a replacement parent,
    // overwrite a destination created after a miss, or replace a modified target.
    char *end = copy_string(copy_string(pid + n, "/fd/"), decimal(digits + sizeof digits, stage));
    copy_string(copy_string(end, "/"), name);
    char *args[MAX_MULTI_FILES + 11];
    long count = 0;
    args[count++] = exe;
    if (flags & BUILD_DEBUG) args[count++] = "--debug";
    if (flags & BUILD_STATS) args[count++] = "--stats";
    if (flags & BUILD_SCALAR) args[count++] = "--scalar";
    if (flags & BUILD_SSE2) args[count++] = "--sse2";
    if (flags & BUILD_AVX2) args[count++] = "--avx2";
    if (emit) args[count++] = emit;
    args[count++] = "-o";
    args[count++] = path;
    for (long i = 0; i < nfiles; i++) args[count++] = raw ? files[i] : inputs[i].path;
    args[count] = 0;
    long status = execute(args, env, &original);
    const char *error = 0, *detail = "";
    if (!status) {
        if (executable && call(access, path, X_OK, 0)) {
            error = "compiler did not produce an executable for ";
            detail = executable;
        } else if (call(lstat, path, &st, 0) || !S_ISREG(st.st_mode) || st.st_nlink != 1)
            error = "compiler did not produce a regular output";
        else if (!matches(exe, &compiler))
            error = "compiler or source changed during build, please retry";
        else {
            int ok = 1;
            for (long i = 0; i < nfiles; i++) {
                if (!matches(inputs[i].path, &inputs[i])) {
                    ok = 0;
                    break;
                }
            }
            if (!ok)
                error = "compiler or source changed during build, please retry";
            else if (resolved(dest, real) < 0 || !equal(parent, real))
                error = "output directory changed during build, please retry";
            else if (existing && (call4(newfstatat, dest, name, &st, AT_SYMLINK_NOFOLLOW) ||
                                  !same_existing(&st, &old)))
                error = "output file changed during build, please retry";
            else
                status = call5(renameat2, stage, name, dest, name, existing ? 0 : RENAME_NOREPLACE);
        }
    }
    empty_directory(stage);
    r = call(unlinkat, dest, tmp, AT_REMOVEDIR);
    if (arena) call(munmap, arena, arena_bytes, 0);
    call(munmap, inputs, inputs_bytes, 0);
    call(munmap, path_buf, path_bytes, 0);
    if (r < 0 && r != -ENOENT) fail(parent, r);
    if (error) reject(error, detail);
    if (status < 0) fail(output, status);
    finish(status);

fallback:
    if (arena) call(munmap, arena, arena_bytes, 0);
    if (inputs) call(munmap, inputs, inputs_bytes, 0);
    if (path_buf) call(munmap, path_buf, path_bytes, 0);
    if (dest >= 0) call(close, dest, 0, 0);
}

static int windows_target(char *target, const char *cpu) {
    char *abi = after(target, cpu);
    return abi && (equal(abi, "-windows") || equal(abi, "-windows-gnu") ||
                   equal(abi, "-pc-windows-gnu") || equal(abi, "-pc-windows-gnullvm"));
}

static void try_build(char **args, char *native, char **env) {
    char *files[MAX_MULTI_FILES];
    long nfiles = 0;
    char *backend = 0, *target = 0, *emit = 0, *output = 0;
    char *fallback = "a.out";
    int flags = 0, phase = 0;
    for (; *args; args++) {
        char *arg = *args, *value, **slot;
        if (source_arg(arg)) {
            if (phase == 2 || nfiles >= MAX_MULTI_FILES) return;
            phase = 1;
            files[nfiles++] = arg;
            continue;
        }
        if (phase == 1) phase = 2;
        if ((value = after(arg, "--backend=")) || equal(arg, "--backend")) slot = &backend;
        else if ((value = after(arg, "--target=")) || equal(arg, "--target")) slot = &target;
        else if ((value = after(arg, "-o=")) || equal(arg, "-o")) slot = &output;
        else if (equal(arg, "-g") || equal(arg, "--debug")) {
            flags |= BUILD_DEBUG;
            continue;
        } else if (equal(arg, "--stats")) {
            flags |= BUILD_STATS;
            continue;
        } else if (equal(arg, "--scalar")) {
            flags |= BUILD_SCALAR;
            continue;
        } else if (equal(arg, "--sse2")) {
            flags |= BUILD_SSE2;
            continue;
        } else if (equal(arg, "--avx2")) {
            flags |= BUILD_AVX2;
            continue;
        } else if (!emit) {
            if (equal(arg, "--emit-c")) fallback = "a.c";
            else if (equal(arg, "--emit-llvm")) fallback = "a.ll";
            else if (equal(arg, "--emit-extern-header")) fallback = "a.h";
            else if (equal(arg, "--emit-arm64")) fallback = "a.s";
            else if (equal(arg, "--emit-riscv64")) fallback = "a.riscv64.s";
            else if (equal(arg, "--emit-x86_64")) fallback = "a.x86_64.s";
            else if (equal(arg, "--emit-x86_64-macos")) fallback = "a.x86_64-macos.s";
            else if (equal(arg, "--emit-x86_64-windows")) fallback = "a.x86_64-windows.s";
            else if (equal(arg, "--emit-arm64-macos")) fallback = "a.arm64-macos.s";
            else if (equal(arg, "--emit-arm64-windows")) fallback = "a.arm64-windows.s";
            else return;
            emit = arg;
            continue;
        } else return;
        if (!value) value = *++args;
        if (*slot || !value || !*value || *value == '-') return;
        *slot = value;
    }
    int debug = flags & BUILD_DEBUG;
    if (!nfiles || (emit && (backend || target || (flags & ~BUILD_STATS))) ||
        (!emit && !backend && !target && !debug) ||
        (backend && !equal(backend, "native") && !equal(backend, "auto"))) return;
    if (target && !equal(target, "x86_64-linux")) {
        if (flags & (BUILD_SSE2 | BUILD_AVX2)) return;
        if (equal(target, "aarch64-linux")) {
            emit = "--emit-arm64-elf";
            fallback = "a.aarch64-linux";
        } else if (equal(target, "riscv32-linux")) {
            emit = "--emit-riscv32-elf";
            fallback = "a.riscv32-linux";
        } else if (equal(target, "riscv64-linux")) {
            emit = "--emit-riscv64-elf";
            fallback = "a.riscv64-linux";
        } else if (equal(target, "loongarch64-linux")) {
            emit = "--emit-loongarch64-elf";
            fallback = "a.loongarch64-linux";
        } else if (equal(target, "powerpc64le-linux")) {
            emit = "--emit-powerpc64le-elf";
            fallback = "a.powerpc64le-linux";
        } else if (equal(target, "s390x-linux")) {
            emit = "--emit-s390x-elf";
            fallback = "a.s390x-linux";
        } else if (equal(target, "i686-linux")) {
            emit = "--emit-i686-elf";
            fallback = "a.i686-linux";
        } else if (equal(target, "armv7-linux")) {
            emit = "--emit-armv7-elf";
            fallback = "a.armv7-linux";
        } else if (debug) return;
        else if (windows_target(target, "x86_64")) {
            emit = "--emit-x86_64-pe";
            fallback = "a.x86_64-windows.exe";
        } else if (windows_target(target, "aarch64")) {
            emit = "--emit-arm64-pe";
            fallback = "a.aarch64-windows.exe";
        } else if (equal(target, "x86_64-macos") || equal(target, "x86_64-apple-darwin")) {
            emit = "--emit-x86_64-macho";
            fallback = "a.x86_64-macos";
        } else if (equal(target, "aarch64-macos") || equal(target, "aarch64-apple-darwin")) {
            emit = "--emit-arm64-macho";
            fallback = "a.aarch64-macos";
        } else if (equal(target, "wasm32-wasip1") || equal(target, "wasm32-wasi")) {
            emit = "--emit-wasm";
            fallback = "a.wasm32-wasip1.wasm";
        } else return;
    }
    struct new_utsname host;
    if (call(uname, &host, 0, 0) || !equal(host.machine, "x86_64")) return;
    char *executable = !emit || (target && !equal(emit, "--emit-wasm")) ? fallback : 0;
    // --backend auto alone uses the CLI's ordinary, relative-path diagnostics.
    compile_new(native, files, nfiles, output ? output : fallback, emit, executable, flags,
                !debug && !target && backend && equal(backend, "auto"), env);
}

// Leave project selection and all other option parsing to the Python CLI.
static void try_run(char **args, char *native, char **env) {
    char *file = 0;
    int locked = 0;
    for (; *args && !equal(*args, "--"); args++) {
        if (equal(*args, "--locked")) locked = 1;
        else if (!file && source_arg(*args)) file = *args;
        else return;
    }
    if (!file) return;
    if (locked) reject("--locked requires a project", "");
    // Reuse the separator (or the file slot) for the program's argv[0].
    if (!*args) args--;

    struct stat st;
    long size = length(file);
    long r = call(stat, file, &st, 0);
    if (r < 0 && r != -ENOENT && r != -ENOTDIR && r != -ELOOP) fail(file, r);
    if (r < 0 || !S_ISREG(st.st_mode) || size <= 3 || file[size - 4] == '/')
        reject("expected a .gd file: ", file);
    if (call(lstat, file, &st, 0) < 0 || !S_ISREG(st.st_mode))
        reject("expected a regular file, found missing or unsafe path: ", file);

    char source[PATH_MAX], compiler[PATH_MAX], output[PATH_MAX];
    r = canonical(file, source, O_NOFOLLOW);
    if (r < 0) fail(file, r);
    r = canonical(*native ? native : ".", compiler, 0);
    if (r < 0) fail(native, r);

    sigset_t original = block_signals();
    char *end = temporary(output, env);
    long fd = call(open, output, O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (fd < 0) {
        call(rmdir, output, 0, 0);
        fail(output, fd);
    }
    copy_string(end, "/main");
    char *build[] = {compiler, "-o", output, source, 0};
    long status = execute(build, env, &original);
    if (!status) {
        args[0] = output;
        status = execute(args, env, &original);
    }
    empty_directory(fd);
    *end = 0;
    r = call(rmdir, output, 0, 0);
    if (r < 0 && r != -ENOENT) fail(output, r);
    if (status < 0) fail("subprocess", status);
    finish(status);
}

static _Noreturn void python(const char *path, char **args, char **env) {
    long error = -ENOENT;
    if (!path) path = "/bin:/usr/bin";
    for (;;) {
        long n = 0;
        while (path[n] && path[n] != ':') n++;
        if (n + sizeof "/python3" > PATH_MAX) {
            if (error == -ENOENT) error = -ENAMETOOLONG;
        } else {
            char file[PATH_MAX];
            join(file, path, n, n ? "/python3" : "python3");
            long r = call(execve, file, args + 1, env);
            if (r == -ENOEXEC) {
                // execvp also accepts executable shell scripts without a shebang.
                args[0] = "/bin/sh";
                args[1] = file;
                fail(args[0], call(execve, args[0], args, env));
            }
            if (r == -EACCES) error = r;
            else if (r != -ENOENT && r != -ENOTDIR) fail(file, r);
        }
        if (!path[n]) fail("python3", error);
        path += n + 1;
    }
}

_Noreturn void launch(long argc, char **argv) {
    char self[PATH_MAX], setting[sizeof "GORDONC=" + PATH_MAX];
    long n = call(readlink, "/proc/self/exe", self, sizeof self);
    if (n < 0) fail("/proc/self/exe", n);
    if (n == sizeof self) fail("/proc/self/exe", -ENAMETOOLONG);
    while (n && self[n - 1] != '/') n--;

    char **original = argv + argc + 1;
    long count = 0;
    while (original[count]) count++;
    char *env[count + 2], *native = variable(original, "GORDONC=");
    for (long i = 0; i < count; i++) env[i] = original[i];
    if (!native) {
        native = copy_string(setting, "GORDONC=");
        join(native, self, n, "gordonc");
        env[count++] = setting;
    }
    env[count] = 0;

    // Consume only the outer options so run arguments and help topics are opaque.
    while (argc > 1 && equal(argv[1], "-C")) {
        if (argc == 2 || !argv[2][0]) {
            print("error: -C requires a directory\n");
            finish(2);
        }
        long error = call(chdir, argv[2], 0, 0);
        if (error < 0) {
            print("error: -C: ");
            print_error(argv[2], error);
            finish(2);
        }
        argv += 2;
        argc -= 2;
    }
    if (argc > 2 && equal(argv[1], "run")) try_run(argv + 2, native, env);
    else if (argc > 2 && (equal(argv[1], "build") || equal(argv[1], "check"))) {
        int check = equal(argv[1], "check");
        if ((source_arg(argv[2]) && !needs_cli(argv + 3)) || direct_args(argv + 2, check)) {
            if (!check) {
                argv[1] = native;
                fail(native, call(execve, native, argv + 1, env));
            }
            argv[0] = native;
            argv[1] = "--check";
            fail(native, call(execve, native, argv, env));
        }
        if (!check) try_build(argv + 2, native, env);
    }

    char cli[PATH_MAX];
    join(cli, self, n, "../tools/cli.py");
    char *args[argc + 4];  // Leave room for the shell fallback at args[0].
    args[1] = "python3";
    args[2] = "-EsB";
    args[3] = cli;
    for (long i = 1; i <= argc; i++) args[i + 3] = argv[i];
    python(variable(original, "PATH="), args, env);
}
