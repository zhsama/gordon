# 用 Gordon 管理项目

把构建好的 `bin/` 加入 `PATH`，确认 `gordon --version` 显示 `gordon 0.1.0`。项目工具使用 Python 3.11 或更新版本的标准库。编译器、运行时和生成的程序无需安装 Python 包。

## 从一个程序开始

在准备放置项目的目录中执行下面的命令。

```sh
gordon new hello
cd hello
gordon check
gordon run
```

程序会打印 `Hello, world!`。修改 `src/main.gd` 后再次执行 `gordon run` 即可。如果目录已经存在，在目录中用 `gordon init`。两个命令都默认生成可执行程序，支持 `--bin` 和 `--lib`，也可以用 `--name hello` 单独指定包名。已有的入口文件或清单会阻止初始化，已有的 `.gitignore` 会保留。

项目命令从当前目录向上查找最近的 `gordon.toml`，因此在 `src/` 中也能构建整个项目。在父目录可用 `gordon -C hello run`。把 `-C 目录` 放在命令前，所有相对路径和程序的工作目录都会从这里开始。连续指定时，下一个目录相对于前一个目录解析。`gordon -C hello dev` 对整个会话生效。

| 命令 | 用途 |
| --- | --- |
| `gordon check` | 检查整个包及其依赖的类型 |
| `gordon lint` | 检查重复条件、不可达语句等[常见问题](lint.md)，不改文件 |
| `gordon build` | 生成 `target/gordon/hello`。库以源码分发，构建库会检查类型 |
| `gordon build --stats` | 重新编译并在标准错误打印生成的函数和优化次数。结果仍可供随后的普通构建复用。使用自建后端时，可加 `--scalar` 对照[批量计算](vectorization.md) |
| `gordon targets` | 查看[支持的目标和后端](targets.md)。例如 `gordon build --target riscv64-linux --backend native` 为 Linux RISC-V 生成程序 |
| `gordon toolchain list` | 查看 Zig 和 Z3 的安装状态，按需用 [`toolchain install`](toolchain.md) 安装 |
| `gordon build --backend llvm --backend-plugin ./generator` | 将检查后的类型树和 LLVM IR 交给[指定生成器](backend-plugins.md)，再链接结果 |
| `gordon link app.ll -o app` | 将 `gordon build --emit-llvm` 导出的中间文件链接成程序 |
| `gordon test --target wasm32-wasip1` | 使用 Node.js 的 [WASI Preview 1](wasm.md) 运行项目测试 |
| `gordon test --target aarch64-linux --backend native --runner /usr/bin/qemu-aarch64` | 用[运行器](targets.md#用运行器执行跨目标程序)执行目标平台的测试。`run` 支持相同参数 |
| `gordon run -- a "b c"` | 构建并在当前工作目录运行程序。原样传递 `--` 后的两个参数，返回程序退出码 |
| `gordon fmt --check` | 检查本包的格式，省略 `--check` 可原地格式化 |
| `gordon doc -o api.md` | 把声明和文档注释写成 Markdown（不接受 `--locked`），详见[格式化与文档](format.md) |
| `gordon verify` | 调用契约验证工具，具体选项见 `gordon verify --help` |
| `gordon lsp` | 在标准输入输出上启动编辑器语言服务 |
| `gordon clean` | 移除工具管理的构建产物和缓存，保留锁文件及其他文件 |

也可以不创建项目，直接使用 `gordon run demo.gd -- arg`、`gordon test demo.gd`、`gordon check demo.gd` 或 `gordon build demo.gd -o demo`。显式文件模式只使用给出的源码，不自动加载包依赖。单文件运行和测试使用临时目录，不生成项目缓存。

直接运行 `gordon` 或 `gordon help` 查看全部命令。用 `gordon help build` 查看构建选项，`gordon help toolchain install` 查看子命令选项。帮助命令不会编译或执行项目。

## 连续开发

在终端运行 `gordon dev` 进入前台会话。看到 `gordon>` 后直接输入 `check`、`run` 或 `build`。每次保存代码后重新输入命令即可看到新结果。`help` 列出命令，`help test` 查看测试选项，`exit` 或 Ctrl+D 退出。会话内的错误会返回提示符，方便修复后重试。

脚本里用 `-c` 指定一条或多条命令。以下操作会先检查项目、生成程序，再用锁定的依赖运行程序。第一条失败的命令会停止整组操作并返回该退出码。

```sh
gordon dev --timings -c check -c 'build --locked' -c 'run --locked'
```

会话只复用命令解析器和已加载的工具模块。每次操作仍会读取项目、检查锁文件和构建缓存，退出后没有后台进程。`--timings` 向标准错误输出每条命令的耗时，包含首次加载相应工具模块的时间，不含启动会话的时间。

命令里的引号和空格按 shell 分词，不展开环境变量、通配符或重定向。用 `run -- "two words"` 传递带空格的参数。使用 `-c` 时标准输入可以留给被运行的程序。非交互环境需要显式指定 `-c`，不会把管道数据当作命令。需要启动语言服务时，在会话外运行 `gordon lsp`。

## 加入本地库

在上面的 `hello/` 里创建相邻的库。

```sh
gordon new ../numbers --lib
gordon add --path ../numbers
gordon tree
```

现在 `hello/gordon.toml` 的内容如下。

```toml
[package]
name = "hello"
version = "0.1.0"

[dependencies]
numbers = { path = "../numbers" }
```

将 `hello/src/main.gd` 改为下面的内容，执行 `gordon run` 会打印 `42`。

```gordon
fn main() -> i64 {
    println(numbers_answer());
    return 0;
}
```

在 `hello/` 中创建一条测试。后面升级依赖时，再跑一次就能知道库的返回值有没有变化。

```sh
mkdir -p tests
cat > tests/answer.gd <<'GD'
fn test_answer() {
    assert(numbers_answer() == 42);
}
GD
gordon test
```

- `src/main.gd` 标记可执行包。没有它时，`src/lib.gd` 标记库。依赖必须是库。每个包递归收集 `src/` 下的 `.gd` 文件。
- 同一程序的顶层名称全局共享。库可以直接声明 `metric::Point`、`pixels::Point`，使用者可直接写完整名称，或在文件开头用 [`use metric::Point;` 和 `use pixels::Point as Pixel;`](language.md#名称与导入) 区分同名类型。包名、文件名不会自动提供前缀。`use` 不改变依赖图或锁文件，见[同名类型示例](../examples/names)。
- 同时维护多个包时，可用[工作区](workspaces.md)的 `--workspace` 和 `--package` 批量选择成员。
- 包名以 ASCII 字母或下划线开头，其余字符可以是 ASCII 字母、数字、下划线或连字符。版本使用三段非负整数，例如 `1.2.0`，每段都不能有前导零。依赖键必须与目标包名一致。
- 除了示例中的字段，清单还可以声明[随包分发的 C 代码](#锁定和缓存)。依赖路径相对于声明它的清单。命令行中的 `--path` 相对于执行命令的目录，添加时自动转成清单中的相对路径。
- `gordon add numbers --path ../numbers` 可额外核对名称。用 `gordon remove numbers` 删除直接依赖。自动编辑支持上面的一行一项格式，无法安全编辑时会提示手动修改。
- 同名依赖必须解析到同一目录。相同库经多条路径到达时只编译一次，`gordon tree` 用 `(*)` 标识重复引用。循环依赖、同名不同目录或重复添加会报错。`gordon metadata` 输出 JSON，包括包列表、依赖边、源码绝对路径和产物目录。

## 标准库和本地版本仓库

`gordon add std` 把工具链自带的标准库复制到本项目。例如，执行后可以在程序中调用 `int_max(2, 3)`。写入 `vendor/std-0.1.0/gordon.toml` 时会规范化清单格式（补出空 `[dependencies]` 节），因此项目 `gordon.lock` 中的 `std` 校验值与 SDK 原 `std/` 目录摘要不同，尽管全部 `src/*.gd` 源码逐字节一致。需要引用单独维护的标准库源码时，改用 `gordon add --path ../std`。

要给其他项目提供固定版本的库，可以用一个普通目录作为本地仓库。接着上面的例子，在 `hello/` 中执行以下命令，将相邻库的路径依赖换成一份固定副本。

```sh
registry="$PWD/../registry"
(cd ../numbers && gordon publish --registry "$registry")
gordon search num --registry "$registry"
gordon remove numbers
gordon add numbers@0.1.0 --registry "$registry"
gordon add std
gordon run --locked
```

- `publish` 在临时目录生成包含传递依赖的源码快照，用编译器检查通过后才发布到 `仓库/包名/版本/`。同名同版本只能重复发布完全相同的快照。源码、文档或测试有变动时，请先修改清单版本。发布不会运行程序或测试。
- `search` 按包名进行不区分大小写的子串匹配，省略查询词会列出全部版本。同一包的版本按主、次、补丁版本号的数值升序排列，例如 `1.2.9` 排在 `1.2.10` 之前。指定本地目录时全程离线。
- 读取版本时校验快照的 SHA-256、包名、版本、依赖边界和锁文件。校验值和源码放在同一个仓库里，只能帮助发现损坏，不能认证发布者。请从可信来源取得仓库。
- `add` 检查库的源码后，把它和传递依赖分别存放在 `vendor/包名-版本/`。相同副本可复用，内容不同的同名目录会保留并报错。
- `remove` 只解除直接依赖，保留磁盘上的副本。检查 `gordon tree` 确认旧副本已无引用后，可自行删除。

需要跨机器分发时，用 `gordon index --registry "$registry" --output ../site` 生成静态快照。部署后，`search`、`add`、定向 `update` 和 `install` 也可显式指定 `--registry https://…`。制作快照、部署要求和信任边界见[静态软件包仓库](catalog.md)。

### 选择和固定版本

在 `add`、`update` 和 `install` 中使用 `--registry` 时，可以指定精确版本，也可以显式写出 `^` 或 `~`。这两个符号遵循 [Cargo 的版本范围规则](https://doc.rust-lang.org/cargo/reference/specifying-dependencies.html#version-requirement-syntax)。Gordon 保留无前缀写法的精确含义，所有写法都要求完整三段版本，不接受通配符、预发布或构建后缀。

| 写法 | 可选版本 |
| --- | --- |
| `numbers@1.2.3` | 仅 `1.2.3` |
| `numbers@^1.2.3` | `>=1.2.3` 且 `<2.0.0` |
| `numbers@^0.2.3` | `>=0.2.3` 且 `<0.3.0` |
| `numbers@^0.0.3` | 仅 `0.0.3`，`^0.0.0` 也只匹配 `0.0.0` |
| `numbers@~1.2.3` | `>=1.2.3` 且 `<1.3.0` |
| `numbers@~0.0.3` | `>=0.0.3` 且 `<0.1.0` |

例如，仓库中有 `0.1.0`、`0.1.10` 和 `0.2.0` 时，`gordon add 'numbers@^0.1.0' --registry "$registry"` 会选择并打印 `numbers@0.1.10`。范围下限本身可以尚未发布。命令只检查范围内版本号最大的快照。没有匹配版本或选中的快照损坏时会报错，不会尝试较低版本。

范围只在本次命令中生效。`add` 和定向 `update` 将选定版本的相对路径写入清单，并在锁文件中记录精确版本和校验值。两者都不保存范围和仓库路径。请将 `vendor/` 中用到的副本、`gordon.toml` 和 `gordon.lock` 一起提交。即使仓库随后发布了新版或已被移走，`gordon build --locked` 也会直接使用这些副本，校验失败时停止构建。

### 切换一个直接依赖的版本

仍在 `hello/` 中操作。先把相邻库 `numbers` 的版本改为 `0.2.0` 并发布，保留原有函数行为。然后切换到新版本，检查依赖树和测试结果。应看到 `numbers v0.2.0` 和 `1 passed`。

```sh
(cd ../numbers &&
    sed -i 's/^version = "0\.1\.0"$/version = "0.2.0"/' gordon.toml &&
    gordon publish --registry "$registry")
gordon update 'numbers@^0.2.0' --registry "$registry"
gordon tree --locked
gordon test --locked
```

- 定向更新必须用 `--registry` 指定本地仓库或 HTTPS 地址，并给出精确版本或范围。要回退到原版，执行 `gordon update numbers@0.1.0 --registry "$registry"`。定向更新会改锁文件，不能与 `--locked` 同用。无参数的 `gordon update` 只刷新当前依赖图的校验值，不切换版本。
- 清单不另存来源。只有直接依赖的路径恰好为 `vendor/包名-当前版本`，并且实际目录与该路径一致时，才能切换。手动放在同一位置的库也按此规则处理。普通 `--path` 依赖继续在源码目录维护。如果要改用仓库副本，先 `gordon remove numbers`，再 `gordon add numbers@0.2.0 --registry "$registry"`。只经其他库引入的依赖应随上游库一起更新。
- 更新前要求现有锁文件与完整依赖图一致。若本地源码或清单有改动，请先检查差异，恢复意外修改或用 `gordon lock` 确认预期修改。新版本及其传递依赖沿用 `add` 的校验和副本复用规则。同名依赖仍须指向同一目录。
- 工具先检查新库，再检查切换后的整个项目，不运行程序或测试。检查或写入失败时保留原清单、锁文件和已有副本。成功后旧版本目录也会保留，便于核对和回退。
- 在工作区中可用 `--package hello` 选择成员。使用 `--workspace` 时，每个成员都必须直接依赖要切换的库。仓库路径相对于执行命令的目录。各成员按清单顺序独立更新，失败时先前已完成的成员会保留变更。

## 安装和卸载程序

在 `hello/` 中安装当前项目，或者从其他目录用 `gordon install --path 项目目录 --root 安装目录`。安装目标必须显式指定，工具不会修改 `PATH`。

```sh
prefix="$PWD/../local"
gordon install --locked --root "$prefix"
"$prefix/bin/hello"
gordon uninstall hello --root "$prefix"
```

可执行包也可以发布。下面的命令从本地仓库中指定的源码版本重新编译安装。

```sh
gordon publish --locked --registry "$registry"
gordon install 'hello@~0.1.0' --registry "$registry" --root "$prefix"
```

从仓库安装时总会校验所选快照的锁文件。即使指定 `--locked`，每次用范围安装时仍会重新选择版本。要在另一台机器上安装同一版，请保留相同的仓库快照，并使用安装时打印的精确版本，例如 `gordon install hello@0.1.0 --registry "$registry" --root "$prefix"`。

安装只接受可执行包，不会运行程序、构建脚本或包内的预编译文件。安装目录的文件系统需要支持硬链接。已有同名文件会阻止安装。卸载时会核对 `bin/` 内的隐藏安装记录和程序内容，记录缺失或程序已被修改时保留文件。升级前请先卸载旧版本。

## 锁定和缓存

如果项目或库需要[调用 C 函数](extern.md)，在该包的 `gordon.toml` 中列出随包分发的实现和本地头文件。

```toml
[native]
sources = ["src/host.c"]
headers = ["src/host.h"]
```

- `sources` 至少包含一个 `.c` 文件，`headers` 可省略。用 `/` 分隔相对于包根目录的路径。为方便跨平台分发，目录和文件名不能以空格或句点结尾，也不能包含[Windows 保留名或字符](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file)。不能用绝对路径、`.` 或 `..` 路径分量、符号链接、同一文件名的重复条目，也不能指向包根下的 `.git/`、`target/` 或 `vendor/`。
- `package`、`vendor`、`publish` 和安装程序会保留声明的文件和相对位置。传递依赖的实现也参与链接。锁文件记录路径，依赖的校验值覆盖这些文件的内容。根包只修改文件内容时可继续用 `--locked`，增删条目时要更新锁文件。
- `check` 只检查 Gordon 声明和调用。在最终生成程序时，默认由 LLVM 后端编译，可选 `--backend c` 或支持该目标的 `--backend native`。包含 C 代码的程序每次构建都重新链接。只导出 IR、汇编或头文件时不执行链接。
- 只使用可信的 C 源码。编译器能读取清单外的头文件，程序也能在 `main` 前执行 C 初始化代码。请显式列全本地头文件，并在部署环境提供匹配的系统头文件与工具链。包管理器不会扫描 `#include`、执行自定义构建脚本或隔离 C 代码。

临时追加的 `--link` 可以传本地 C 源文件、目标文件和静态库。工作区内路径以启动命令时的目录为准，先应用 `-C`。这类文件在清单源码之后按参数顺序传入，需要自行保留，锁文件不记录它们。

建议把 `gordon.toml` 和 `gordon.lock` 一起提交。首次构建会创建锁文件，平常执行构建、运行、测试、基准、打包或修改依赖时自动刷新。只查看 `tree` 或 `metadata` 不会写锁文件。

锁文件记录包名、版本、包类型、相对路径和依赖关系。每个依赖的 SHA-256 校验值覆盖其清单、源码相对路径和文件内容。根包可以继续改源码，不必每次改锁。依赖的测试和文档不参与编译，也不计入校验值。

```sh
gordon lock
gordon check --locked
gordon test --locked
gordon build --locked
```

在持续集成中使用后三条命令。`--locked` 遇到缺失或过期的锁文件会在编译前失败，并保留原文件。确认依赖变动后，在开发环境执行 `gordon lock` 或无参数的 `gordon update` 刷新。两个命令都只读取本地路径，不查询网络版本。

程序、测试和基准的缓存键包括编译器内容、输入路径、源码内容和入口选项。命中时还会校验输出文件的内容。编译失败或检测到编译期间输入有变动时，工具会保留上次成功的产物。等编辑完成后重新执行命令即可。

同一项目中的构建、清理、锁文件更新和依赖编辑会依次执行。工具对项目根目录使用目录锁（POSIX 使用 `flock` 协作锁，Windows 使用内核互斥体），进程退出后自动释放。编辑器和其他项目对共享路径依赖的修改不受这把锁约束。安装和卸载另行锁定安装目录下的 `bin/`。

`run`、`test` 和 `bench` 在启动程序前释放项目锁。测试和基准会先构建全部选中的入口，再依次执行。工具用临时硬链接保留本次选中的程序，因此运行期间可以执行 `clean` 或重新构建，后续入口和基准迭代仍使用原来的程序。项目文件系统需要支持目录锁和硬链接。

构建中断后可以直接重试。工具会根据磁盘上的文件内容核对缓存记录。依赖编辑中断后，先检查 `gordon.toml`，确认内容后运行 `gordon lock` 即可更新锁文件。请勿手动编辑 `target/gordon/` 中的文件。遇到同名的自有文件或已手动修改的产物，请先移走该文件。

## 测试和基准

用前面创建的 `hello/tests/answer.gd` 练习列出测试、按名称筛选和运行全部测试。

```sh
gordon test --list
gordon test answer
gordon test
```

工具在本包的 `src/` 和 `tests/` 中查找名称最后一段以 `test_` 开头的函数，`test_answer` 和 `numbers::test_answer` 都能被发现。可以用区分大小写的名称子串筛选。每个入口必须无参数，返回 `void` 或 `i64`。每个测试在包根目录启动独立进程，退出码为零表示通过。一个测试运行失败后还会运行其余测试，最后汇总，任一失败则命令返回 1。编译错误会中止本次执行。依赖包的测试需进入各自目录单独运行。

同时选择多个测试时，随工具链提供的编译器按批次生成可执行文件。每个进程通过自己启动文件的名称选择测试，`argc()` 仍是 1。每批有独立的缓存记录。测试不共享全局变量、内存或退出状态。自定义运行器需要保留收到的程序文件名。若运行器会改名，使用 `gordon test --no-batch`，每个入口就会分别编译。通过 `GORDONC` 指定其他版本的编译器时默认分别编译。

[`gordon verify --tests`](verification.md#验证项目测试) 静态验证测试及其调用的函数，还会检查选中的 `i64` 测试是否返回零，不会运行测试。验证上例时，先给 `numbers_answer` 加上后置条件 `ensures result == 42;`，让调用方能证明断言。再运行 `gordon verify --tests --function test_answer` 精确选择这个入口。

工作区中可用 `gordon verify --tests --workspace --locked` 逐包验证，每个选中的包都需要有测试。导出证明时用 `--package NAME` 选择一个成员，`--emit-smt` 的路径相对于该成员目录。

基准始终分别编译，沿用相同的入口规则，在本包的 `src/` 和 `benches/` 查找 `bench_` 函数。`gordon bench --iterations 15` 报告每个函数在 15 次独立进程运行中的耗时中位数，默认运行 5 次。计时包含进程启动和程序 I/O，不含编译。测量短函数时请在基准内部循环足够多次，并使用计算结果。

## 离线分发

```sh
gordon vendor ../hello-offline --locked
(cd ../hello-offline && gordon build --locked)
gordon package --locked
```

`vendor` 要求目标目录尚不存在。它导出一个完整项目，把所有传递依赖放进新项目的 `vendor/`，重新生成相对路径清单和锁文件。复制这个目录到另一台装好工具链的机器即可构建。

`package` 将同样的内容写入 `target/gordon/hello-0.1.0.tar.gz`。归档按路径排序，固定文件时间、权限和所有者信息。使用相同工具链和输入时，可以复现相同的归档字节。两个命令都不执行项目代码，也不替代编译或测试。

导出内容限于生成的清单和锁文件、各包 `src/` 下的 `.gd`、根包 `tests/` 和 `benches/` 下的 `.gd`、各包 `[native]` 列出的 `.c` 和 `.h`，以及各包已有的 `README.md`、`LICENSE` 和 `LICENSE.md`。其他运行时数据需另行准备。源码目录内的符号链接会被拒绝。运行、测试或测量外部项目之前请先审阅源码及其依赖。

## 从 Gordan 项目迁移

- **直接沿用旧项目**：仅包含 `gordan.toml` 与配对 `gordan.lock`（`# Generated by Gordan.`）的既有项目、工作区和本地/静态 HTTPS 仓库快照，可直接运行 `gordon check/build/test/run/verify --locked` 与 `gordon add/install --registry`；工具按实际清单文件名校验依赖摘要，**不会改写 `gordan.lock`**。已有未修改的 `vendor/<包名>-<版本>/gordan.toml` 副本在 `add`/`update` 命中同版本时会原地复用且不改写，若内容变动、多出文件、存在双清单或符号链接则仍拒绝替换。
- **构建输出与忽略规则**：无论新旧项目，Gordon 的默认产物与缓存均写入 `target/gordon/`（`gordon clean` 仅清理该目录，不触碰遗留 `target/gordan/`）；`gordon new` / `init` 生成的 `.gitignore` 为 `/target/`，同时忽略新旧两套构建目录，且启动器、项目命令与 `verify -o` / `--emit-smt` 均拒绝写入新旧清单、锁文件和 `target/gordon/`、`target/gordan/`。
- **冲突、不可变发布与旧安装回执**：同一目录同时存在 `gordon.toml` 与 `gordan.toml`、清单与锁文件跨配对（如 `gordon.toml` 旁残留 `gordan.lock`）、在旧项目目录执行 `gordon init`，或同一应用同时存在 `.<name>.gordon-install` 与 `.<name>.gordan-install` 时均会直接报错拒绝。仓库发布快照按字节不可变：已发布同版本的旧包（含 `gordan.toml`）不能用改名为 `gordon.toml` 后的不同字节原地覆盖，重新发布时须升级版本号。`gordon install` 拒绝覆盖已有文件或孤立旧回执；`gordon uninstall` 会核验并安全移除未修改的旧 `gordan-install-v1` 安装。
- **渐进迁移到规范命名**：`gordon new`、`init`、`vendor`、`package`、`publish` 及 `add` 写入 `vendor/` 时始终产出规范 `gordon.toml` + `gordon.lock`。手动迁移既有项目时，执行 `mv gordan.toml gordon.toml`，移除 `gordan.lock`（或改为 `gordon.lock`），再运行 `gordon lock` 生成新版 `gordon.lock`（`# Generated by Gordon.` 与更新后的依赖摘要）；随后按需删除旧 `target/gordan/` 即可。
