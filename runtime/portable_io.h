
#include <errno.h>
#include <fcntl.h>
#ifdef _WIN32
#include <windows.h>
#include <shellapi.h>
#include <io.h>
#include <wchar.h>
typedef HANDLE GFile;
typedef wchar_t GChar;
enum { G_PATH_CAP = 8192, G_SHARE = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE };
#else
#ifdef __wasip1__
#include <wasi/api.h>
#else
#include <signal.h>
#include <sys/socket.h>
#endif
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
typedef int GFile;
typedef char GChar;
enum { G_PATH_CAP = 4096 };
#endif

#ifndef G_DIRECT
static int g_arg_count;
static GChar **g_args;
#endif

static inline G g_argc(void) {
    return (G)g_arg_count;
}

static inline G g_arg(G i) {
    if (i >= g_argc()) g_fail("index out of bounds");
    const GChar *s = g_args[i];
#ifdef _WIN32
    int n = (int)wcslen(s);
    if (!n) return g_string("", 0);
    int size = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, s, n, NULL, 0, NULL, NULL);
    if (!size) g_fail("invalid argument");
    G result = g_array(size, 1);
    if (!WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, s, n,
                             (char *)g_data(result), size, NULL, NULL))
        g_fail("invalid argument");
    return result;
#else
    return g_string(s, strlen(s));
#endif
}

static inline G g_monotonic_ns(void) {
    const G billion = 1000000000;
#ifdef _WIN32
    LARGE_INTEGER ticks, frequency;
    if (!QueryPerformanceFrequency(&frequency) || frequency.QuadPart <= 0 ||
        !QueryPerformanceCounter(&ticks) || ticks.QuadPart < 0)
        g_fail("monotonic clock failed");
    G rate = (G)frequency.QuadPart, count = (G)ticks.QuadPart;
    if (rate > UINT64_MAX / billion) g_fail("monotonic clock failed");
    G seconds = count / rate, fraction = count % rate * billion / rate;
#else
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now)) g_fail("monotonic clock failed");
    G seconds = (G)now.tv_sec, fraction = (G)now.tv_nsec;
#endif
    if (fraction >= billion || seconds > (INT64_MAX - fraction) / billion)
        g_fail("monotonic clock failed");
    return seconds * billion + fraction;
}

static int g_write_all(GFile file, const void *bytes, size_t n) {
    const unsigned char *p = bytes;
    while (n) {
        size_t chunk = n > (1u << 20) ? (1u << 20) : n;
#ifdef _WIN32
        DWORD done;
        if (!WriteFile(file, p, (DWORD)chunk, &done, NULL) || !done) return 0;
#else
        ssize_t done = write(file, p, chunk);
        if (done < 0 && errno == EINTR) continue;
        if (done <= 0) return 0;
#endif
        p += done;
        n -= (size_t)done;
    }
    return 1;
}

static void g_print_bytes(const void *bytes, size_t n, G fd, G newline) {
#ifdef _WIN32
    GFile file = GetStdHandle(fd == 1 ? STD_OUTPUT_HANDLE : STD_ERROR_HANDLE);
#else
    GFile file = (int)fd;
#endif
    if (!g_write_all(file, bytes, n) || (newline && !g_write_all(file, "\n", 1)))
        g_fail("write failed");
}

static inline void g_print_int(G x, G fd, G newline) {
    char text[21];
    char *end = text + sizeof text - 1;
    char *start = g_decimal(end, x);
    *end = '\n';
    g_print_bytes(start, (size_t)(end - start) + !!newline, fd, 0);
}

static inline void g_print_str(G x, G fd, G newline) {
    g_print_bytes(g_data(x), (size_t)g_len(x), fd, newline);
}

static inline void g_print_bool(G x, G fd, G newline) {
    g_print_bytes(x ? "true" : "false", x ? 4 : 5, fd, newline);
}

static inline _Noreturn void g_exit(G code) {
    exit((int)(code & 255));
}

static inline _Noreturn void g_panic(G s) {
    g_print_bytes("panic: ", 7, 2, 0);
    g_print_str(s, 2, 1);
    g_exit(101);
}

static void g_path(G path, GChar *out) {
    G n = g_len(path);
    const unsigned char *p = g_data(path);
    if (!n || n >= 4096 || memchr(p, 0, (size_t)n)) g_fail("invalid path");
#ifdef _WIN32
    wchar_t name[4096];
    int len = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (const char *)p,
                                  (int)n, name, 4095);
    if (!len) g_fail("invalid path");
    name[len] = 0;
    DWORD size = GetFullPathNameW(name, G_PATH_CAP - 8, out, NULL);
    if (!size || size >= G_PATH_CAP - 8) g_fail("invalid path");
    // Extended paths must be absolute and use a distinct prefix for UNC shares.
    if (size >= MAX_PATH - 32 && wcsncmp(out, L"\\\\?\\", 4) && wcsncmp(out, L"\\\\.\\", 4)) {
        int unc = !wcsncmp(out, L"\\\\", 2);
        int prefix = unc ? 8 : 4;
        memmove(out + prefix, out + 2 * unc, (size + 1 - 2 * unc) * sizeof *out);
        wmemcpy(out, unc ? L"\\\\?\\UNC\\" : L"\\\\?\\", prefix);
    }
#else
    memcpy(out, p, (size_t)n);
    out[n] = 0;
#endif
}

#ifdef _WIN32
typedef BY_HANDLE_FILE_INFORMATION GFileInfo;
static int g_file_info(G path, GFileInfo *info) {
    GChar name[G_PATH_CAP];
    g_path(path, name);
    GFile file = CreateFileW(name, 0, G_SHARE, NULL, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, NULL);
    if (file == INVALID_HANDLE_VALUE) return 0;
    int ok = GetFileInformationByHandle(file, info);
    CloseHandle(file);
    return ok;
}
#else
typedef struct stat GFileInfo;
static int g_file_info(G path, GFileInfo *info) {
    GChar name[G_PATH_CAP];
    g_path(path, name);
    int status;
    do status = stat(name, info); while (status && errno == EINTR);
    return !status;
}

static int g_open(const char *name, int flags, mode_t mode) {
    int fd;
    do fd = open(name, flags, mode); while (fd < 0 && errno == EINTR);
    return fd;
}
#endif

static inline G g_same_file(G a, G b) {
    GFileInfo x, y;
    if (!g_file_info(a, &x) || !g_file_info(b, &y)) return 0;
#ifdef _WIN32
    return x.dwVolumeSerialNumber == y.dwVolumeSerialNumber &&
           x.nFileIndexHigh == y.nFileIndexHigh && x.nFileIndexLow == y.nFileIndexLow;
#else
    return x.st_dev == y.st_dev && x.st_ino == y.st_ino;
#endif
}

static int g_close(GFile file) {
#ifdef _WIN32
    return CloseHandle(file);
#else
    return close(file) == 0;
#endif
}

static size_t g_read_some(GFile file, unsigned char *p, size_t n, int packets) {
#ifdef _WIN32
    (void)packets;
    DWORD got;
    if (!ReadFile(file, p, (DWORD)n, &got, NULL)) {
        DWORD error = GetLastError();
        if (error == ERROR_BROKEN_PIPE || error == ERROR_HANDLE_EOF) return 0;
        if (error != ERROR_MORE_DATA || !got) g_fail("read failed");
    }
#else
    ssize_t got;
    if (packets) {
#ifdef __wasip1__
        // Preview 1 cannot peek at packet lengths. Never silently truncate a datagram.
        g_fail("read failed");
#else
        // Peek before consuming. MSG_TRUNC in msg_flags works on both Linux and Darwin.
        struct iovec data = {p, n};
        struct msghdr msg = {.msg_iov = &data, .msg_iovlen = 1};
        do got = recvmsg(file, &msg, MSG_PEEK); while (got < 0 && errno == EINTR);
        if (got < 0) g_fail("read failed");
        if (msg.msg_flags & MSG_TRUNC) return n + 1;
        do got = recvmsg(file, &msg, 0); while (got < 0 && errno == EINTR);
        if (msg.msg_flags & MSG_TRUNC) g_fail("read failed");
#endif
    } else {
        do got = read(file, p, n); while (got < 0 && errno == EINTR);
    }
    if (got < 0) g_fail("read failed");
#endif
    return (size_t)got;
}

static G g_read_stream(GFile file, G hint, int packets) {
    G input = g_array(hint, 1);
    size_t n = 0;
    for (;;) {
        size_t room = g_input_capacity(input) - n;
        if (!packets && room > (1u << 20)) room = 1u << 20;
        if (!room && !packets) {
            // Probe EOF before doubling a full buffer. A byte read would truncate a packet.
            unsigned char extra;
            if (!g_read_some(file, &extra, 1, 0)) break;
            input = g_grow_input(input, n);
            g_data(input)[n++] = extra;
            continue;
        }
        size_t got = g_read_some(file, g_data(input) + n, room, packets);
        if (!got) break;
        if (got > room) input = g_grow_input(input, n);
        else n += got;
    }
    return g_finish_input(input, n);
}

static inline G g_read_stdin(void) {
#ifdef _WIN32
    return g_read_stream(GetStdHandle(STD_INPUT_HANDLE), 0, 0);
#elif defined(__wasip1__)
    __wasi_fdstat_t info;
    if (__wasi_fd_fdstat_get(0, &info)) g_fail("read failed");
    return g_read_stream(0, 0, info.fs_filetype == __WASI_FILETYPE_SOCKET_DGRAM);
#else
    int type = 0, status;
    socklen_t size = sizeof type;
    do status = getsockopt(0, SOL_SOCKET, SO_TYPE, &type, &size); while (status && errno == EINTR);
    if (status && errno != ENOTSOCK) g_fail("read failed");
    return g_read_stream(0, 0, type == SOCK_DGRAM || type == SOCK_SEQPACKET);
#endif
}

static inline G g_read_file(G path) {
    GChar name[G_PATH_CAP];
    g_path(path, name);
    G hint = 0;
#ifdef _WIN32
    GFile file = CreateFileW(name, GENERIC_READ, G_SHARE, NULL, OPEN_EXISTING, 0, NULL);
    LARGE_INTEGER size;
    if (file == INVALID_HANDLE_VALUE) {
#else
    GFile file = g_open(name, O_RDONLY, 0);
    struct stat info;
    if (file < 0) {
#endif
        g_print_str(path, 2, 1);
        g_fail("read failed");
    }
#ifdef _WIN32
    if (GetFileType(file) == FILE_TYPE_DISK && GetFileSizeEx(file, &size)) hint = (G)size.QuadPart;
#else
    if (!fstat(file, &info) && S_ISREG(info.st_mode)) hint = (G)info.st_size;
#endif
    // On 32-bit Linux let g_array check the full off_t before reading or allocating.
#if !defined(__linux__) || SIZE_MAX > UINT32_MAX
    if (hint > (1u << 30)) hint = 0;
#endif
    G data = g_read_stream(file, hint, 0);
    if (!g_close(file)) g_fail("read failed");
    return data;
}

static int g_write_close(GFile file, G data) {
    int ok = g_write_all(file, g_data(data), (size_t)g_len(data));
    return g_close(file) && ok;
}

static inline void g_write_file(G path, G data) {
    GChar name[G_PATH_CAP];
    g_path(path, name);
#ifdef _WIN32
    GFile file = CreateFileW(name, GENERIC_WRITE, G_SHARE, NULL, CREATE_ALWAYS, 0, NULL);
    if (file == INVALID_HANDLE_VALUE) g_fail("write failed");
#else
    GFile file = g_open(name, O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (file < 0) g_fail("write failed");
#endif
    if (!g_write_close(file, data)) g_fail("write failed");
}

#ifdef _WIN32
static int g_replace_exe(const wchar_t *temp, const wchar_t *name) {
    if (MoveFileExW(temp, name, MOVEFILE_REPLACE_EXISTING)) return 1;
#if defined(FILE_RENAME_FLAG_POSIX_SEMANTICS) && NTDDI_VERSION >= 0x0A000002
    // Request POSIX replacement of an open target when the filesystem supports it.
    HANDLE file = CreateFileW(temp, DELETE, G_SHARE, NULL, OPEN_EXISTING, 0, NULL);
    if (file == INVALID_HANDLE_VALUE) return 0;
    DWORD bytes = (DWORD)(wcslen(name) * sizeof *name);
    DWORD size = sizeof(FILE_RENAME_INFO) + bytes;
    FILE_RENAME_INFO *info = calloc(1, size);
    int ok = 0;
    if (info) {
        info->Flags = FILE_RENAME_FLAG_REPLACE_IF_EXISTS | FILE_RENAME_FLAG_POSIX_SEMANTICS;
        info->FileNameLength = bytes;
        memcpy(info->FileName, name, bytes);
        ok = SetFileInformationByHandle(file, FileRenameInfoEx, info, size);
        free(info);
    }
    CloseHandle(file);
    return ok;
#else
    return 0;
#endif
}
#endif

static inline void g_write_exe(G path, G data) {
    GChar name[G_PATH_CAP];
    g_path(path, name);
#ifdef __wasip1__
    // Preview 1 cannot set executable permissions.
    (void)data;
#else
    GChar temp[G_PATH_CAP + 32];
#ifdef _WIN32
    const GChar *end = wcsrchr(name, L'\\');
    unsigned long id = GetCurrentProcessId();
#else
    const GChar *end = strrchr(name, '/');
    unsigned long id = (unsigned long)getpid();
#endif
    size_t prefix = end ? (size_t)(end + 1 - name) : 0;
    memcpy(temp, name, prefix * sizeof *temp);
    for (unsigned i = 0; i < 32; ++i) {
#ifdef _WIN32
        if (swprintf(temp + prefix, 32, L".gordan-%lu", id + i) < 0) break;
        if (!_wcsicmp(name, temp)) continue;
        GFile file = CreateFileW(temp, GENERIC_WRITE, 0, NULL, CREATE_NEW, 0, NULL);
        if (file == INVALID_HANDLE_VALUE) {
            if (GetLastError() == ERROR_FILE_EXISTS) continue;
            break;
        }
        if (g_write_close(file, data) && g_replace_exe(temp, name)) return;
        DeleteFileW(temp);
#else
        char digits[20];
        char *limit = digits + sizeof digits;
        char *start = g_decimal(limit, id + i);
        size_t n = (size_t)(limit - start);
        memcpy(temp + prefix, ".gordan-", 8);
        memcpy(temp + prefix + 8, start, n);
        temp[prefix + 8 + n] = 0;
        if (!strcmp(name, temp)) continue;
        GFile file = g_open(temp, O_WRONLY | O_CREAT | O_EXCL, 0755);
        if (file < 0) {
            if (errno == EEXIST) continue;
            break;
        }
        if (g_write_close(file, data) && !rename(temp, name)) return;
        unlink(temp);
#endif
        break;
    }
#endif
    g_fail("write failed");
}

static G g_entry(void);

int main(int argc, char **argv) {
#ifdef _WIN32
    (void)argc;
    (void)argv;
    _setmode(2, _O_BINARY);
    g_args = CommandLineToArgvW(GetCommandLineW(), &g_arg_count);
    if (!g_args) g_fail("out of memory");
#else
#ifdef G_DIRECT
    g_block_sigpipe();
#elif !defined(__wasip1__)
    if (signal(SIGPIPE, SIG_IGN) == SIG_ERR) g_fail("write failed");
#endif
    g_arg_count = argc;
    g_args = argv;
#endif
    G code = g_entry();
    g_reset((GMark){0});
#ifdef _WIN32
    LocalFree(g_args);
#endif
    return (int)(code & 255);
}

