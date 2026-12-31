# 分发和安装 Gordon

## 使用发布包

在 Linux x86-64 上，把归档和同名的 `.sha256` 文件放在同一个目录，先检查摘要，再解压。以下命令用的是 0.1.0 版。

```sh
release=gordon-0.1.0-linux-x86_64
sha256sum -c "$release.tar.gz.sha256"
tar -xzf "$release.tar.gz"
export PATH="$PWD/$release/bin:$PATH"
gordon doctor
```

摘要可以检查文件是否完整。请从可信来源获取归档和摘要。保留整个解压目录，命令会在其中查找编译器、Python 工具和标准库。项目命令和[安装诊断](doctor.md)需要能从 `PATH` 找到 Python 3.11 或更高版本。验证和[复核证明](replay.md)还需要 Z3 共享库。Linux x86-64 的静态启动器通过 `/proc/self/exe` 定位自身。

### 复核标准库

`gordon-0.1.0-stdlib-proof.tar.gz` 是配套的可选证明记录。把它和同名的 `.sha256` 文件放在 SDK 根目录，使用全新的临时目录解压。以下命令重新生成证明义务、交给 Z3 求解，再核对源码和测试入口。

```sh
sha256sum -c gordon-0.1.0-stdlib-proof.tar.gz.sha256
proof=$(mktemp -d)
tar -xzf gordon-0.1.0-stdlib-proof.tar.gz -C "$proof"
bin/gordon replay "$proof/stdlib" --source std --locked -j 3
```

也可以自己生成记录。`--tests` 从测试入口验证断言和可达的函数实例。另一次不带 `--tests` 的调用覆盖库本身的定义。泛型只验证实际实例化的类型。复核范围和版本要求见[证明重放](replay.md)。

```sh
work=$(mktemp -d)
bin/gordon verify std --tests --locked --total -j 3 --timeout-ms 30000 --emit-smt "$work/stdlib"
bin/gordon verify std --locked --total -j 3 --timeout-ms 30000
```

## 其他主机的发行包

归档名使用**主机**的目标名，例如 `gordon-0.1.0-aarch64-linux.tar.gz` 和 `gordon-0.1.0-x86_64-windows.zip`。解压后使用其中的 `bin/gordon` 或 `bin\gordon.exe`。跨平台发行包里已经包含为主机生成的 `gordonc`；除 Linux x86-64 的原生启动器外，其他可移植主机包的 `bin/gordon` 均通过 Python 启动器运行，要求运行环境具备 Python 3.11 或更高版本（仅直接调用 `bin/gordonc` 不依赖 Python）。Windows 启动器查找 `python.exe`，也可将 `GORDON_PYTHON` 设为解释器的完整路径；POSIX 可移植包的 `bin/gordon` 使用 `#!/usr/bin/env python3`，不使用 `GORDON_PYTHON`。

```powershell
$archive = "gordon-0.1.0-x86_64-windows.zip"
$expected = ((Get-Content "$archive.sha256") -split " ")[0]
if ((Get-FileHash -Algorithm SHA256 $archive).Hash -ne $expected) { throw "Checksum mismatch" }
Expand-Archive -LiteralPath $archive -DestinationPath .
$env:Path = "$PWD\gordon-0.1.0-x86_64-windows\bin;$env:Path"
gordon targets
gordon doctor
```

macOS 发行包（`gordon-0.1.0-aarch64-macos.tar.gz` 与 `gordon-0.1.0-x86_64-macos.tar.gz`）的 `bin/gordon` 为 Python 启动器，要求 `PATH` 中可用的 `python3` 为 3.11 或更高版本（若以带版本号的解释器调用 `build.py install --from` 完成安装，直接运行 `gordon` 时仍需 `PATH` 中的 `python3` 满足 3.11+）。在 macOS 上可用内置的 `shasum` 核对摘要：

```sh
release=gordon-0.1.0-aarch64-macos   # Intel 主机换为 gordon-0.1.0-x86_64-macos
shasum -a 256 -c "$release.tar.gz.sha256"
tar -xzf "$release.tar.gz"
export PATH="$PWD/$release/bin:$PATH"
gordon doctor
```

macOS 归档内的 `bin/gordonc` 仅作 ad hoc 签名、未经 Developer ID 签名或 Apple 公证，且尚未在 Darwin/macOS 真机运行验证（详见[macOS 后端说明](macos.md)）。下载归档并在本机运行时，请先核对 SHA-256 摘要并遵循系统的信任与安全提示。托管 Z3 的最低 macOS 版本要求另见[管理 Zig 和 Z3](toolchain.md)。

所有主机发行包的默认本机构建都不需要外部[链接工具](targets.md)。显式选择 LLVM、C 或汇编路径时需要这些工具。可以显式运行 `gordon toolchain install zig`，也可以配置现有的 Clang 或 C 工具链。用 `gordon bootstrap` 可在临时目录[重建并测试本机编译器](bootstrap.md)。如需仅为另一平台生成程序，使用 `gordon build --target` 即可，无须下载对方的发行包。

### 在主机上检查解压后的工具链

解压后运行 `python3 tools/check_host.py`，Windows 使用 `python tools\check_host.py`。脚本使用随包的编译器，忽略 `GORDONC`。临时目录需要支持执行程序和创建硬链接。整个检查离线进行，安装目录可以只读。

脚本运行 `doctor`，要求自举的 stage1 与 stage2 逐字节相同，按锁文件构建、运行和测试 `frequencies`，再通过标准输入输出请求语言服务器查找工作区符号并检查正常退出。可按主机支持情况指定 `--backend native`、`--backend llvm` 或 `--backend c`，`doctor` 始终检查默认配置。已[安装 Z3](toolchain.md) 时可加 `--verify`，验证并运行示例，重放证明并核对源码和可执行文件。

## 安装、升级与卸载

安装、升级和卸载统一由随源码与各发行包分发的 `build.py` 完成。三种来源共用同一套暂存、校验与回滚路径，不维护双套安装实现：

- **预构建归档或已解压 SDK（无需系统 C 编译器，须来自可信来源）**：传入 `--from PATH`，支持 `.tar.gz`/`.zip` 发行归档或已解压的 SDK 目录（包括只读目录），不会重新自举，也不受 `GORDON_ZIG` 等交叉编译环境变量影响。归档同目录存在 `<归档名>.sha256` 时会自动校验摘要，也可用 `--sha256` 显式指定校验文件或 64 位十六进制摘要；解包与核验会检查归档格式、gzip CRC-32/ISIZE 尾部、顶层版本号与清单完整性（拒绝未登记文件或空目录），**且暂存验证阶段会加载包内 `build.py` 发布清单并执行候选 `gordon doctor`**——上述检查用于防范损坏与篡改，不能替代可信来源或沙箱隔离，请仅对可信归档或 SDK 使用 `--from`。
- **从可信源码引导**：省略 `--from`，在支持[从种子构建](seed.md)的主机上运行 `./build.py install` 或 `./build.py upgrade`（可配合 `--frozen-x86`）。源码引导在独立临时目录完成，不改动原源码树（支持只读源码目录）；若缺少 C 编译器、编译失败或中途中断，既有安装不会被删除。

### 从预构建发行包或只读 SDK 安装与升级

仅下载了发布归档和同名 `.sha256` 文件时（未克隆仓库，或已安装的旧版本 `build.py` 尚无 `upgrade` 命令），先校验并解压新版本归档，再用新包内的 `build.py` 安装或升级：

```sh
prefix="$HOME/.local"
release="gordon-0.1.0-linux-x86_64"
sha256sum -c "$release.tar.gz.sha256"
tar -xzf "$release.tar.gz"

# 全新安装（前缀已有安装时拒绝覆盖）
python3 "$release/build.py" install --from "$release" --prefix "$prefix"
export PATH="$prefix/bin:$PATH"
gordon doctor

# 或安全升级既有安装（先暂存预检，再切换，捕获失败或中断时自动回滚旧版）
python3 "$release/build.py" upgrade --from "$release" --prefix "$prefix"
```

如果已在源码目录或已安装含新版 `build.py` 的目录内，也可以直接把归档路径传给 `--from`（自动校验同名 `.sha256`）：

```sh
python3 build.py install --from "$release.tar.gz" --prefix "$prefix"
python3 build.py upgrade --from "$release.tar.gz" --prefix "$prefix"
```

### 从源码引导安装与升级

在[支持从种子构建](seed.md)的 Linux、macOS 或 Windows 主机上运行下列命令。需要 Python 3.11+ 与 GNU C11 工具链。运行 Linux x86-64 的完整测试还需要 GCC、GNU binutils 和 Z3。构建目录和临时目录都需要允许执行程序，必要时设置 `TMPDIR`。

```sh
prefix="$HOME/.local"
./build.py install --prefix "$prefix"
./build.py upgrade --prefix "$prefix"
export PATH="$prefix/bin:$PATH"
gordon doctor
```

安装会在未指定外部 Python 缓存目录时预编译随包的 Python 模块，并写入 `.gordon-install.sha256` 安装回执。预编译只加速匹配的解释器，不改变发布归档。Linux x86-64 原生安装将文件放到 `$prefix/lib/gordon-0.1.0-linux-x86_64`（`x86_64-linux-musl` 等其他主机使用对应目标名后缀），并在 `$prefix/bin` 下创建 `gordon` 和 `gordonc` 的相对符号链接。

Windows 的两个命令直接放在版本目录的 `bin` 下，不建立全局符号链接。以下 PowerShell 在当前会话添加 x64 安装路径，ARM64 主机将后缀换为 `aarch64-windows`：

```powershell
$prefix = "$HOME\gordon-sdk"
$release = "gordon-0.1.0-x86_64-windows"
# 从已解压的预构建发行目录安装（无需 C 编译器）
python "$release\build.py" install --from "$release" --prefix "$prefix"
# 或直接安装 ZIP 归档：python "$release\build.py" install --from "$release.zip" --prefix "$prefix"
# 或从源码引导：python build.py install --prefix "$prefix"
$env:Path = "$prefix\lib\$release\bin;$env:Path"
gordon doctor
```

### 安全边界、平台限制与卸载

- **保护用户改动与无关文件**：升级和卸载前都会核对 `.gordon-install.sha256` 安装回执，POSIX 上还会核对 `bin/gordon`、`bin/gordonc` 软链指向。若版本目录内有修改、新增文件或目录，或命令被替换为自定义脚本，工具会原样保留并退出；请先备份改动或移走旧目录后再全新安装。前缀内其他工具、无关软链和个人目录不受影响，外部硬链接伙伴保留原内容与权限位。
- **属主与软链规则**：POSIX 上要求 `prefix`、`lib`、`bin`、版本目录全树及命令软链属于当前有效用户（`st_uid == geteuid()`）；允许 root 或当前用户的常规父级软链（例如 `/var` 或软链 `TMPDIR`）以及严格留在前缀内部的 `lib`/`bin` 软链（例如 `prefix/bin -> commands/bin`），拒绝软链 `prefix` 本身、异属主父级软链和逃逸出前缀之外的软链。
- **支持只读旧版本目录**：**安装完成后版本目录可以只读（如 `0500`）**。只要 `prefix/lib` 与（POSIX 下的）`prefix/bin` 对当前用户可写，`build.py upgrade` 和 `uninstall` 通过同父目录重命名退场与清理，不会因旧版本目录只读而阻断。共享安装时可在安装前设 `umask 022`，把自己的项目建在可写目录中；要运行随包示例，请将 `examples/` 和 `std/` 一起复制到可写目录并保持相对位置。
- **并发、切换提交状态、残留恢复与断电边界**：
  - **并发串行化与信号保护**：同前缀上的安装、升级、卸载通过目录锁串行化（POSIX 为 `flock`，Windows 为内核互斥体；并发首次安装新建前缀时自动重试并在确认目录 inode 一致后才清理自建空目录）。等待目录锁期间收到 `SIGINT`/`SIGTERM` 或重试耗尽时，等待方仅在无阻塞拿到有效目录锁时才清理自建空目录，否则立即退出且绝不删除并发胜出方的 `prefix/bin` 或 `prefix/lib`；**若并发双方最终都失败，可能仅残留可复用的空目录**（如空的 `prefix/`、`prefix/lib`、`prefix/bin`），不影响后续重新 `install`。候选版本会先暂存、检查可执行格式并在隔离环境中通过 `gordon doctor`（Linux x86-64 原生还会检查空 `PATH` 编译运行）后再切入，切入后再次核验；切入与临时目录清理阶段屏蔽 `SIGINT`/`SIGTERM`，捕获到的常规错误或信号会自动回滚到旧版并清理暂存目录与临时目录。
  - **切换后旧目录遇锁占用时的行为与恢复办法**：跨版本目录 `upgrade` 或 `uninstall` 若在切入/摘链后尝试将旧版本目录重命名为退场目录时本身即被系统文件锁阻挡（提交点之前），工具会**自动回滚**（恢复原命令软链与旧目录，移除新暂存目录）并保留旧版本不变。一旦旧目录已完成退场重命名且切换提交（新版本已切入并验收通过，或旧命令软链与旧目录已重命名退场），若随后删除退场目录（`prefix/lib/.gordon-rollback-*` 或 `.gordon-retire-*`）被系统文件锁阻挡（如 Windows/Wine 下的 `WinError 5`/`32` 或 POSIX NFS `EBUSY`），工具**不会回滚已完成的切换**，而是返回非零退出码并在错误信息中明确说明已完成升级/卸载（`upgraded ...` / `uninstalled ...`）以及未能删除的退场目录路径。此时新版本（或卸载状态）已经生效，只需关闭仍在运行的 Gordon 进程后手动删除提示中的 `.gordon-rollback-*` / `.gordon-retire-*` 目录即可；该隐藏退场目录不被视作正式版本，也不阻断后续 `upgrade`、`uninstall` 或 `install`。
  - **断电与 `SIGKILL` 边界**：工具不承诺抗 `SIGKILL` 或突然断电的跨目录事务原子性（受限于操作系统无法原子替换非空目录，且不提供目录树 `fsync` 事务日志）。同版本目录原地升级（如 `gordon-0.1.0-linux-x86_64` 升级至同名目录）切换瞬间会先将旧目录重命名为 `prefix/lib/.gordon-rollback-*` 再移入新目录，并发读者可能短暂遇到 `ENOENT`；跨目标标签升级分两次 `os.replace` 替换 `bin/gordon` 与 `bin/gordonc`。若恰逢 `SIGKILL` 或断电中断，请先检查 `prefix/lib/gordon-<版本>-<目标>` 与 `prefix/bin/{gordon,gordonc}` 状态：清理残留的 `.gordon-stage-*`/`.gordon-failed-*`；若正式版本目录缺失而 `.gordon-rollback-*` 仍在，将其重命名回原版本目录名并补齐 `prefix/bin` 软链（或重新执行 `upgrade`）即可恢复。
  - **归档信任前提、受支持主机与 Windows 限制**：`--from` 仅面向可信归档或 SDK 目录，校验和与格式/清单检查用于核验完整性而非隔离不受信任代码。安装和升级仅接受具备直出与自举支持的 13 种主机（9 种 Linux 架构、Windows x64/ARM64、macOS x64/ARM64），明确拒绝 FreeBSD、Android、WASI 等不支持主机安装。Windows 无 POSIX UID 校验（依赖目录 ACL），且系统会锁定运行中的 `gordon.exe`/`gordonc.exe` 与占用工作目录的进程，因此在 Windows 上执行升级或卸载前应关闭该前缀下正在运行的工具并从安装目录之外调用。

卸载只需要 Python，无需源码树或 C 工具链：

```sh
prefix="$HOME/.local"
./build.py uninstall --prefix "$prefix"
# 若已删除源码树，可直接调用已安装副本内的 build.py（不写 .pyc）
"$prefix/lib/gordon-0.1.0-linux-x86_64/build.py" uninstall --prefix "$prefix"
```

Windows 卸载示例：

```powershell
python "$prefix\lib\gordon-0.1.0-x86_64-windows\build.py" uninstall --prefix "$prefix"
```

直接解压使用的发布包没有安装记录。从 `PATH` 移除对应条目，确认已另存自己的项目后即可移走解压目录。用 `gordon install` 安装的应用由 [`gordon uninstall`](packages.md#安装和卸载程序) 单独管理。

## 从 Gordan 0.1.0 改名与迁移说明

源码扩展名 `.gd`、版本号 `0.1.0`、标准库包名 `std` 及内部运行时 ABI（`gd_*` 等）保持不变；面向用户的命令、路径与对外接口统一改为 `Gordon` / `gordon`：

- **命令与启动器**：`gordan` / `gordanc` 改为 `gordon` / `gordonc`。Linux 原生启动器与 Python CLI 同步禁止 `-o` 覆写 `target/gordon`、`gordon.{toml,lock}` 及旧 `target/gordan`、`gordan.{toml,lock}`。
- **SDK 安装与退场**：新版目录 `lib/gordon-0.1.0-<host>` 与回执 `.gordon-install.sha256` 同既有 `gordan-0.1.0-<host>` 物理隔离，互不覆盖。安装并验活新版后，使用旧安装自带的 `$prefix/lib/gordan-0.1.0-<host>/build.py uninstall --prefix "$prefix"` 安全移除旧版。
- **工具链环境变量与缓存**：全部环境变量改为 `GORDONC`、`GORDON_HOME`、`GORDON_ZIG`、`GORDON_Z3`、`GORDON_CC`、`GORDON_CLANG`、`GORDON_ANDROID_CLANG`、`GORDON_PYTHON`，托管工具链目录改为 `~/.gordon/toolchains`（Windows 为 `%USERPROFILE%\.gordon\toolchains`）。Gordon 不静默回退读取 `GORDANC`、`GORDAN_*` 或 `~/.gordan`；原有 `~/.gordan` 保持不动，离线环境可用 `gordon toolchain install zig --archive ...` 装入 `~/.gordon`。
- **项目清单、锁与构建缓存**：新项目默认生成 `gordon.toml`、`gordon.lock`、缓存 `target/gordon/`（`.gordon-cache`）及应用安装回执 `.<name>.gordon-install`（`gordon-install-v1`）。既有单清单旧项目（`gordan.toml` 配 `gordan.lock`）及旧仓库快照可直接运行 `--locked`（构建输出落 `target/gordon/`、不改写 `gordan.lock` 或 `target/gordan/`）；双清单/跨配对锁/双应用回执等冲突一律拒绝；`gordon uninstall` 可安全移除未修改的旧 `.<name>.gordan-install` 安装。渐进迁移与冲突规则见[从 Gordan 项目迁移](packages.md#从-gordan-项目迁移)。
- **编辑器、外部插件与 FFI/Wasm 导出**：VS Code 扩展改为 `gordon.gordon`（`gordon-0.1.0.vsix`、`gordon.path` / `gordon.lint`、任务 `"type": "gordon"`、语法 `source.gordon`），安装新扩展后请卸载旧 `gordan.gordan`；C 导出改为 `gordon.{c,h,o,so,dylib,dll,lib}`、符号前缀 `gordon_<NAME>` 与宏 `GORDON_SHARED`；Wasm 导出改为 `gordon.{wasm,json,mjs}` 与自定义节 `gordon.interface`；外部后端插件协议参数改为 `--gordon-backend-v1`。

## 发布前检查

```sh
./build.py test
./build.py dist
```

只需生成发布包时直接执行第二条即可。两条命令都从种子重建，逐字节比较三个原生阶段，并在临时目录里复制一份安装内容。Windows 打包为 ZIP，其他主机为 tar.gz。Linux x86-64 之外的主机执行 `tools/check_host.py --backend native` 和各包的 `test --locked`，包括标准库。额外的 Z3 核对可运行 `python tools/check_host.py --verify`。

在 Linux x86-64，`test` 在工作树发现 Python 测试，`dist` 在临时副本发现测试，直接从通过检查的副本打包，确保归档使用同一批输入。两条命令都在临时副本中完成下列检查，结束后清除副本。

- 用 `doctor` 编译并运行小程序，用 `fmt --check` 检查全部随包的 `.gd` 文件，包括编译器、运行时常量、标准库、示例和基准。
- 对标准库和带锁文件的示例逐个运行 `test --locked`。用实际输入检查词数、频次和中位数的输出，并运行跨包同名类型示例。
- 重建本机编译器，运行 ABI 边界测试。完整验证标准库和[带溢出检查的算术](checked-math.md)，复核浮点颜色转换示例的源码和可执行文件。
- 完整验证并运行 `examples/proofs/verified.gd`。从 `main` 开始，用 `--locked --allow-io --total` 验证[分隔符查找项目](tutorial.md)，生成可执行文件和证明记录。单次求解上限为 30 秒。随后执行 `replay --binary` 核对证明及文件摘要，并用该项目的 `tests/cli.py` 检查同一产物的实际输入输出和退出状态。

`dist` 在检查通过后写出 `build/gordon-0.1.0-linux-x86_64.tar.gz` 和同名的 `.sha256` 文件。归档和安装共用 [build.py](../build.py) 中的文件清单。`dist`、`install` 和 `upgrade` 仅编译清单中的编译器模块，日常构建和 `test` 沿用 `compiler/*.gd`。新增发布文件时同步更新清单。清单内文件必须是普通文件，路径不得经过符号链接。发布包保留 VS Code 扩展源码和 npm 锁文件，排除本地依赖、扩展安装包、构建缓存、临时项目和验证记录。

归档成员按相对路径排序，所有者和时间戳归零。两个原生命令、根目录的 `build.py` 和 `gordon` 权限为 `0755`，其余文件为 `0644`。gzip 不记录文件名和构建时间。比较两次构建时应固定发布文件内容、宿主工具链、Python 和压缩库版本。

### 创建其他主机的发行包

在已通过 `./build.py dist` 检查的 Linux x86-64 工作树使用固定版本的 Zig。用 `python3 tools/distribute.py --help` 查看可打包的主机。`--all` 在 `build/` 下为每种主机生成归档和校验文件。

```sh
python3 tools/distribute.py --target x86_64-windows
python3 tools/distribute.py --all
```

打包脚本从发布清单读取编译器源码，由 Gordon 直接生成 Windows、macOS 和八种非 x86-64 Linux 主机的编译器。额外的 `x86_64-linux-musl` 主机包用 Zig 从编译器生成的 C11 文件构建。Windows 另用 Zig 构建启动器，其他可移植主机包使用 Python 启动器。主机包不包含 Zig、Python、Z3 或操作系统 SDK。交叉打包本身不运行目标程序，详见[平台测试说明](targets.md)。

## Linux x86-64 无系统编译器时复核自举

在解压目录或安装的版本目录里执行。输出写到临时目录，发布目录可以只读。两次编译都不需要从 `PATH` 查找其他命令。两次 `cmp` 均应成功。

```sh
work=$(mktemp -d)
export LC_ALL=C
PATH=/nonexistent bin/gordonc compiler/*.gd build/runtime.gd -o "$work/first"
PATH=/nonexistent "$work/first" compiler/*.gd build/runtime.gd -o "$work/second"
cmp bin/gordonc "$work/first"
cmp "$work/first" "$work/second"
```

这一步使用发布包里的运行时常量。修改汇编后仍需从源码重新生成，详见[自举流程](architecture.md)。
