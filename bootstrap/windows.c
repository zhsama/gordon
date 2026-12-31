#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

// CreateProcessW counts the terminating NUL in its command line limit.
enum { LIMIT = 32767 };

static int fail(const char *message) {
    fprintf(stderr, "error: %s\n", message);
    return 1;
}

static const wchar_t *python(void) {
    static wchar_t name[LIMIT], path[LIMIT], resolved[LIMIT];
    DWORD n = GetEnvironmentVariableW(L"GORDON_PYTHON", name, LIMIT);
    if (n >= LIMIT || wcschr(name, L'"')) return NULL;
    if (!n) wcscpy(name, L"python.exe");
    if (wcspbrk(name, L"\\/:")) return name;

    // Passing a bare name to CreateProcessW would search the project before PATH.
    n = GetEnvironmentVariableW(L"PATH", path, LIMIT);
    if (!n || n >= LIMIT) return NULL;
    n = SearchPathW(path, name, L".exe", LIMIT, resolved, NULL);
    return n && n < LIMIT ? resolved : NULL;
}

static const wchar_t *arguments(void) {
    // Only argv[0] has simple quote rules. Leave the entire suffix to Python's CRT.
    const wchar_t *s = GetCommandLineW();
    int quoted = 0;
    while (*s && (quoted || (*s != L' ' && *s != L'\t'))) {
        if (*s == L'"') quoted = !quoted;
        s++;
    }
    return s;
}

int main(void) {
    static const wchar_t script[] = L"\\tools\\cli.py";
    static wchar_t path[LIMIT + _countof(script)], command[LIMIT];
    DWORD n = GetModuleFileNameW(NULL, path, LIMIT);
    if (!n || n >= LIMIT) return fail("cannot locate gordon.exe");
    wchar_t *file = wcsrchr(path, L'\\');
    if (!file) return fail("cannot locate the Gordon bin directory");
    if (!GetEnvironmentVariableW(L"GORDONC", NULL, 0)) {
        wcscpy(file, L"\\gordonc.exe");
        if (!SetEnvironmentVariableW(L"GORDONC", path)) return fail("cannot set GORDONC");
    }
    *file = 0;
    wchar_t *bin = wcsrchr(path, L'\\');
    if (!bin) return fail("cannot locate the Gordon installation");
    wcscpy(bin, script);
    DWORD attrs = GetFileAttributesW(path);
    if (attrs == INVALID_FILE_ATTRIBUTES || (attrs & FILE_ATTRIBUTE_DIRECTORY))
        return fail("cannot find tools/cli.py in the Gordon installation");

    const wchar_t *exe = python();
    if (!exe) return fail("cannot find Python 3.11+, set GORDON_PYTHON or put python.exe on PATH");
    // Embedded Python's ._pth can exclude even the script's own directory.
    int length = swprintf(command, LIMIT,
        L"\"%ls\" -IB -X utf8 -c \"import os,runpy,sys; "
        L"sys.version_info >= (3,11) or sys.exit('error: Gordon requires Python 3.11+'); "
        L"sys.argv.pop(0); sys.path.insert(0,os.path.dirname(sys.argv[0])); "
        L"runpy.run_path(sys.argv[0],run_name='__main__')\" \"%ls\"%ls",
        exe, path, arguments());
    if (length < 0 || length >= LIMIT) return fail("Python command line too long");

    STARTUPINFOW startup = {.cb = sizeof startup};
    PROCESS_INFORMATION process;
    if (!CreateProcessW(exe, command, NULL, NULL, TRUE, 0, NULL, NULL, &startup, &process)) {
        fprintf(stderr, "error: cannot start Python (Windows error %lu), check GORDON_PYTHON or PATH\n",
                GetLastError());
        return 1;
    }
    CloseHandle(process.hThread);
    DWORD status;
    BOOL done = WaitForSingleObject(process.hProcess, INFINITE) == WAIT_OBJECT_0 &&
                GetExitCodeProcess(process.hProcess, &status);
    CloseHandle(process.hProcess);
    if (!done) return fail("cannot get the Python exit code");
    return (int)status;
}
