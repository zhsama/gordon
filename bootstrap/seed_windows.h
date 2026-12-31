#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <fcntl.h>
#include <io.h>
#include <wchar.h>

static inline char **seed_windows_init(int *argc) {
    FILE *streams[] = {stdin, stdout, stderr};
    for (int i = 0; i < 3; ++i) {
        int fd = _fileno(streams[i]);
        if (fd >= 0 && _setmode(fd, _O_BINARY) == -1)
            seed_panic(SEED_STR("cannot set binary mode"));
    }

    // The narrow CRT argv may already have lost characters in the active code page.
    wchar_t **wide = CommandLineToArgvW(GetCommandLineW(), argc);
    if (!wide) seed_panic(SEED_STR("cannot read command line"));
    char **args = seed_alloc(*argc, sizeof *args);
    for (int i = 0; i < *argc; ++i) {
        int n = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, wide[i], -1, NULL, 0, NULL, NULL);
        if (!n) seed_panic(SEED_STR("invalid argument"));
        args[i] = seed_alloc(n, 1);
        if (!WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, wide[i], -1, args[i], n, NULL, NULL))
            seed_panic(SEED_STR("invalid argument"));
    }
    LocalFree(wide);
    return args;
}

enum { SEED_PATH_CAP = 8192, SEED_SHARE = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE };

static void seed_path(seed_str path, wchar_t *out) {
    wchar_t name[4096];
    if (!path.len || path.len >= 4096 || memchr(path.data, 0, path.len))
        seed_panic(SEED_STR("invalid path"));
    int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (const char *)path.data,
                                (int)path.len, name, 4095);
    if (!n) seed_panic(SEED_STR("invalid path"));
    name[n] = 0;
    DWORD size = GetFullPathNameW(name, SEED_PATH_CAP - 8, out, NULL);
    if (!size || size >= SEED_PATH_CAP - 8) seed_panic(SEED_STR("invalid path"));
    // Reserve room for the sibling temporary name before reaching MAX_PATH.
    if (size >= MAX_PATH - 32 && wcsncmp(out, L"\\\\?\\", 4) && wcsncmp(out, L"\\\\.\\", 4)) {
        int unc = !wcsncmp(out, L"\\\\", 2);
        int prefix = unc ? 8 : 4;
        memmove(out + prefix, out + 2 * unc, (size + 1 - 2 * unc) * sizeof *out);
        wmemcpy(out, unc ? L"\\\\?\\UNC\\" : L"\\\\?\\", prefix);
    }
}

static inline FILE *seed_open_input(seed_str path) {
    wchar_t name[SEED_PATH_CAP];
    seed_path(path, name);
    return _wfopen(name, L"rb");
}

static bool seed_file_info(seed_str path, BY_HANDLE_FILE_INFORMATION *info) {
    wchar_t name[SEED_PATH_CAP];
    seed_path(path, name);
    HANDLE file = CreateFileW(name, 0, SEED_SHARE, NULL, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, NULL);
    if (file == INVALID_HANDLE_VALUE) return false;
    bool ok = GetFileInformationByHandle(file, info);
    CloseHandle(file);
    return ok;
}

static inline bool seed_same_file(seed_str first, seed_str second) {
    BY_HANDLE_FILE_INFORMATION a, b;
    return seed_file_info(first, &a) && seed_file_info(second, &b) &&
           a.dwVolumeSerialNumber == b.dwVolumeSerialNumber &&
           a.nFileIndexHigh == b.nFileIndexHigh && a.nFileIndexLow == b.nFileIndexLow;
}

static bool seed_write_all(HANDLE file, seed_str data) {
    while (data.len) {
        DWORD done, chunk = data.len > (1u << 20) ? (1u << 20) : (DWORD)data.len;
        if (!WriteFile(file, data.data, chunk, &done, NULL) || !done) return false;
        data.data += done;
        data.len -= done;
    }
    return true;
}

static inline void seed_write_file(seed_str path, seed_str data) {
    wchar_t name[SEED_PATH_CAP];
    seed_path(path, name);
    HANDLE file = CreateFileW(name, GENERIC_WRITE, SEED_SHARE, NULL, CREATE_ALWAYS, 0, NULL);
    if (file == INVALID_HANDLE_VALUE) seed_panic(SEED_STR("cannot open output file"));
    bool ok = seed_write_all(file, data);
    if (!CloseHandle(file) || !ok) seed_panic(SEED_STR("write failed"));
}

static bool seed_replace_exe(HANDLE file, FILE_RENAME_INFO *info, DWORD size) {
    info->ReplaceIfExists = TRUE;
    if (SetFileInformationByHandle(file, FileRenameInfo, info, size)) return true;
#if defined(FILE_RENAME_FLAG_POSIX_SEMANTICS) && NTDDI_VERSION >= 0x0A000002
    // Some filesystems also allow replacing an open target.
    info->Flags = FILE_RENAME_FLAG_REPLACE_IF_EXISTS | FILE_RENAME_FLAG_POSIX_SEMANTICS;
    return SetFileInformationByHandle(file, FileRenameInfoEx, info, size);
#else
    return false;
#endif
}

static inline void seed_write_exe(seed_str path, seed_str data) {
    wchar_t name[SEED_PATH_CAP], temp[SEED_PATH_CAP + 32];
    seed_path(path, name);
    const wchar_t *slash = wcsrchr(name, L'\\');
    if (!slash || !slash[1]) seed_panic(SEED_STR("invalid path"));
    size_t prefix = slash + 1 - name;
    wmemcpy(temp, name, prefix);

    // Keep the exclusive handle through rename or cleanup so neither operation
    // can act on a different file that took over the temporary name.
    DWORD bytes = (DWORD)(wcslen(name) * sizeof *name);
    DWORD size = sizeof(FILE_RENAME_INFO) + bytes;
    FILE_RENAME_INFO *info = seed_alloc(size, 1);
    info->FileNameLength = bytes;
    memcpy(info->FileName, name, bytes);
    unsigned long id = GetCurrentProcessId();
    for (unsigned i = 0; i < 32; ++i) {
        if (swprintf(temp + prefix, 32, L".gordan-%lu", id + i) < 0) break;
        if (!_wcsicmp(name, temp)) continue;
        HANDLE file = CreateFileW(temp, GENERIC_WRITE | DELETE, 0, NULL, CREATE_NEW, 0, NULL);
        if (file == INVALID_HANDLE_VALUE) {
            if (GetLastError() == ERROR_FILE_EXISTS) continue;
            break;
        }
        bool ok = seed_write_all(file, data) && FlushFileBuffers(file) && seed_replace_exe(file, info, size);
        if (!ok) {
            FILE_DISPOSITION_INFO discard = {.DeleteFile = TRUE};
            if (!SetFileInformationByHandle(file, FileDispositionInfo, &discard, sizeof discard)) {
                CloseHandle(file);
                seed_panic(SEED_STR("cannot remove temporary executable"));
            }
        }
        if (!CloseHandle(file) || !ok) seed_panic(SEED_STR("cannot write executable"));
        return;
    }
    seed_panic(SEED_STR("cannot create executable"));
}
