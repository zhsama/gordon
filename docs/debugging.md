# 用 GDB 调试原生程序

在仓库根目录运行下面两条命令。`--debug` 或 `-g` 让 Gordon 把函数名、源文件、行号和列号写入 Linux 可执行文件。调试版保留默认优化。

```sh
bin/gordon build --debug examples/proofs/mutual.gd -o build/parity
gdb build/parity
```

在 GDB 中逐行执行。`tbreak` 设置一次性断点，这样递归调用不会在同一点反复停下。

```text
tbreak even
run
list
tbreak mutual.gd:11
continue
info line *$pc
continue
```

以 Linux x86-64 上的 GNU GDB 16.3 为例，第一次停在 `even` 的前置条件。第一次调用的参数为 0，函数直接返回。后续执行 `even(42)` 时，第二个断点停在 `return odd(n - 1);`。最后一次 `continue` 会运行余下的断言并正常退出。

## 调试项目

```sh
bin/gordon -C examples/frequencies build --debug --locked
gdb examples/frequencies/target/gordon/frequencies
```

项目的普通构建和调试构建使用同一输出路径。切换模式会重建。项目移动、源文件改名时，调试版也需要重新生成。`gordon run --debug` 运行带调试信息的程序，不自动启动调试器。`gordon dev` 中的 `build` 和 `run` 接受相同的选项。

`gordon` 把源文件的绝对路径传给编译器。这样调试器从其他工作目录启动时也能找到源码。分发带调试信息的程序前，请留意文件中包含这些路径。直接使用 `gordonc` 时，文件名按命令行原样记录。若使用了相对路径，可以从当初构建的目录启动 GDB，或在 GDB 中执行 `directory /path/to/build-directory`。

在 Linux x86-64 上，规范路径的显式单文件或连续多文件（**仅 `-g`/选定目标/后端/导出等需要内存暂存快照的路径受至多 512 个 `.gd` 文件与动态快照上限约束**）执行 `gordon build -g`（含新建输出与原地原子替换已有的单硬链接常规输出文件），只要编译器二进制与全部源文件的**合并输入体积**不超过 `min(宿主总内存 / 16, RLIMIT_AS / 4, 16 MiB)`、具备足够空闲文件描述符且匿名内存映射成功，即可直接由原生启动器完成，避免重复启动 Python（16 MiB 保守上限用于在保持动态资源限制的同时避免并发父子进程内存倒退超过 Python，并缓冲 `sysinfo` 不感知容器 `memory.max` 的影响）。普通无暂存快照的直通构建（如 `-o` 前置后接多文件，已实测 600 文件；以及源文件在前时的交错参数直通）不受 512 文件或 16 MiB 快照上限限制。项目构建（`gordon.toml`/`gordon.lock`/`--locked`）、暂存快照路径超过 512 个文件、选项夹在多个源文件之间、非规范/符号链接/硬链接/目录或特殊目标、合并输入超预算（或受紧缩 `RLIMIT_AS`、`RLIMIT_DATA`、可用 FD 不足触发）及其他平台主机仍自动回退 Python CLI，语义一致。若两个并发构建同时指向同一输出路径，后完成的一方可能提示目标文件在构建期间发生变化并要求重试；此外无法承诺完全消除最后一次状态核对与替换之间的极短竞争窗口。

## 可以看到什么

- 适用于[九种 Linux 原生直出目标](linux-abi.md)，包括大端 s390x 和三种 32 位目标。交叉构建时选择相应的调试器和执行环境。Windows、macOS、WASI、外部后端以及显式选择 libc 的目标尚不提供此选项。
- 按源码文件和行号、可达函数名设置断点。命名空间或具体泛型实例名称可以加单引号，例如 `break 'choice::select[i64]'`。生成代码可能没有内联函数的独立入口，合并成一组指令的语句也不一定都有停靠点。用 `gordon build` 时可以再加 `--scalar` 关闭可选优化。
- 当前没有局部变量位置、类型布局或专用栈展开信息。调试器能否还原完整调用链取决于架构、优化和栈帧布局。运行时内部指令没有虚构的源码行号。

[源码行表](../compiler/debug.gd)按 [DWARF 4](https://dwarfstd.org/doc/DWARF4.pdf) 第 6.2 节编码，地址宽度和字节序跟随目标。[ELF 输出器](../compiler/debug_elf.gd)在原有可加载段之后附加符号和调试节。程序头和机器码保持不变。可使用 `readelf --debug-dump=decodedline build/parity` 查看地址与源码行，`llvm-dwarfdump --verify build/parity` 检查调试信息。位置无关程序运行时的绝对地址还包含加载基址，在调试器里直接用 `info line *$pc` 查询即可。
