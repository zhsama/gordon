# 用一个命令管理多个 Gordon 包

在同一目录下维护多个项目时，可以用一份 `gordon.toml` 列出成员。执行 `gordon test --workspace` 会依次测试所有成员，`gordon test --package numbers` 只测试名为 `numbers` 的包。两条命令都可以在工作区根目录、成员目录或成员的 `src/` 中执行。

## 建一个程序和一个库

将工具链的 `bin/` 加入 `PATH` 后，在空目录里执行以下命令。

```sh
gordon new numbers --lib
gordon new app --name hello
(cd app && gordon add --path ../numbers)

cat > gordon.toml <<'EOF'
[workspace]
members = ["numbers", "app"]
EOF

cat > app/src/main.gd <<'EOF'
fn main() {
    println(numbers_answer());
}
EOF

gordon lock --workspace
gordon build --workspace --locked
./app/target/gordon/hello
gordon test --workspace --locked
```

程序会打印 `42`。工作区清单中的 `app` 是目录，命令行中的 `hello` 来自 `app/gordon.toml` 的 `[package].name`。将两个包列为成员不会自动建立依赖，示例中的 `gordon add` 会把库的相对路径写入程序的清单。

```sh
gordon check --package hello --locked
(cd app/src && gordon test --package numbers --list)
gordon test --package hello --package numbers answer
(cd app && gordon run --locked)
```

- `--workspace` 选择所有成员。`--package NAME` 可以重复，指定的包各执行一次。两种选择方式互斥。
- 从成员中省略选择参数时，原有单包命令照常工作。虚拟根目录没有默认包，需要显式选择。未列入清单的项目不能借用外层工作区进行选择。
- 按 `members` 中的顺序串行执行。成员名和命令写到标准错误，标准输出保留各包原有的内容。某个成员失败后立即停止并返回失败状态，已经完成的写入会保留。
- 不要把工作区选择参数和显式输入文件、项目路径或标准输入混用。单文件模式和 `run`、`add`、`tree`、`metadata`、`package` 等单包操作仍按[项目命令](packages.md)使用。

## 常用命令

| 命令 | 作用 |
| --- | --- |
| `gordon lock --workspace` | 分别创建或刷新成员锁文件 |
| `gordon check --workspace --locked` | 使用各包已有的锁文件检查类型 |
| `gordon build --package hello` | 在 `app/target/gordon/` 中构建程序，读取依赖源码 |
| `gordon test --workspace --list` | 列出各成员匹配的测试，不生成锁文件 |
| `gordon bench --workspace --iterations 10` | 每个匹配的基准运行 10 次 |
| `gordon fmt --workspace --check` | 检查成员源码、测试和基准的格式。省略 `--check` 会原地修改 |
| `gordon doc --workspace` | 依次将各成员的 Markdown 文档写到标准输出 |
| `gordon lint --workspace --locked --deny-warnings` | 每个成员单独检查，发现警告时返回非零退出码 |
| `gordon verify --workspace --allow-io --locked` | 使用各成员的锁文件验证契约，允许标准输入输出 |
| `gordon clean --workspace` | 清理成员各自管理的构建产物，保留锁文件 |

`test` 和 `bench` 沿用单包的名称筛选规则。`verify` 需要系统 Z3 共享库，`--function NAME` 会在每个选中的包中查找同一入口。可用 `gordon verify --help` 查看完整选项。

指定输出文件或验证记录目录时只能选一个成员。路径相对于该成员的根目录，父目录必须已经存在。下面的命令分别生成 `numbers/api.md` 和 `numbers/proof/`。

```sh
gordon doc --package numbers -o api.md
gordon verify --package numbers --emit-smt proof
```

输出路径不能是绝对路径，不能包含 `..`、经过符号链接、跨入其他项目，或占用源码、清单、锁文件和 `target/gordon/`。`--emit-smt` 要求新目录。多包生成文档可用 `gordon doc --workspace > all.md`，由 shell 指定汇总文件。

## 清单规则与 Cargo 的区别

- 只支持虚拟根目录。根清单仅含 `[workspace]` 下非空的 `members` 数组。逐个列出相对目录，例如 `["libs/math", "apps/demo"]`。不展开通配符，不自动添加路径依赖，也不支持嵌套成员或继承根配置。
- 成员必须位于根目录下，路径不能包含 `..` 或经过符号链接。每个成员都要有独立的[包清单和源码入口](packages.md)。成员目录和包名必须唯一。选择单包时也会校验整份成员列表。
- 各成员独立解析路径依赖。构建、检查、测试、基准、锁定和验证会在执行前检查所选包的依赖图，拒绝循环依赖和缺失的包。选择程序不会顺带测试、格式化或清理它依赖的库。
- 各包保留自己的 `gordon.lock` 和 `target/gordon/`，根目录不生成共享锁文件或缓存。修改库源码后，依赖它的程序的锁文件可能过期。确认修改后执行 `gordon lock --workspace`，再用 `--locked` 检查。支持 `--locked` 的命令包括 `lock`、`build`、`check`、`lint`、`test`、`bench` 和 `verify`。
- 成员间没有统一事务或全局锁。`test` 和 `bench` 会运行项目代码，执行前请确认来源可信。
