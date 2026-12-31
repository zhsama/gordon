# 检查 Gordon 安装

在任意目录运行 `gordon doctor`。看到 `Ready to build and run.` 就可以开始写程序。命令只做本地检查，不联网、不安装软件，也不读取当前项目或更新锁文件。

如果出现 `[FAIL]`，先按该行提示修复，再运行一次。

- 使用与当前 CPU 和操作系统匹配的[发行包](distribution.md)，准备 Python 3.11 或更高版本。POSIX 系统在 `PATH` 中查找 `python3`（不使用 `GORDON_PYTHON`），Windows 在 `PATH` 中查找 `python.exe`，也可用 `GORDON_PYTHON` 指定。
- 核对编译器路径和版本。默认使用与 `gordon` 放在一起的 `gordonc`。如果之前设置过错误的路径，执行 `unset GORDONC` 再试。
- 所有发行包支持的主机都能直接生成程序。显式选择 LLVM 或 C 后端时还要有链接工具。用 `gordon targets` 确认默认后端，按[平台说明](targets.md)选择 Clang、C 编译器或托管 Zig。
- 命令在临时目录编译小程序，确认它打印一行 `42` 并正常退出，随后清理文件。遇到权限错误时，把 `TMPDIR` 指向可写且允许运行程序的目录。

`[warn]` 表示可选功能不可用，不影响普通程序的编译和运行。

| 需要的功能 | 处理方法 |
| --- | --- |
| `gordon add std` | 从同一版本的发布包恢复完整的 `std/` 目录。 |
| [验证契约](verification.md) | `gordon verify` 需要 Z3 共享库。用 [`gordon toolchain install z3`](toolchain.md) 安装，或使用兼容的系统库。 |
| [从种子重建编译器](seed.md) | 准备 GNU C11 编译器或 Zig。报告显示找到的驱动和嵌入 x86 运行时的方式，不会在诊断时重建编译器。 |

脚本可用 `gordon doctor --json`。顶层 `ok` 表示必需检查是否通过，`version` 是 Gordon 工具版本。`checks` 按名称列出已执行的检查，每项包含 `ok`、`required` 和 `message`。通过时退出码为 0，必需检查失败为 1，参数错误为 2。
