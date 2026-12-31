# 从 Gordon 调用 C

已有 C 函数时，用 `extern "C" fn` 写出接口。项目可以用 `[native]` 把实现随包分发，单文件程序可用 `--link` 直接指定实现。反过来，需要 C、Rust 或 Python 调用 Gordon 函数时用 [`gordon export`](interop.md)。两个方向的数组接口不同，请使用对应命令生成的头文件。

## 先运行一个例子

[校准程序](../examples/interop/calibrate.gd)从标准输入读取原始字节。它借给 [C 函数](../examples/interop/calibrate.c)一段只读输入和一个可写的浮点数组。C 函数按 `样本 × 0.5 − 1` 写入各项，返回平均数。

```gordon
extern "C" fn calibrate(samples: str, values: vecf, gain: f64, offset: f64) -> f64;
```

在已构建的仓库根目录，用有 Clang 或[托管 Zig](toolchain.md) 的主机运行下面的命令。只有 GCC 的主机也可加 `--backend c`。

```sh
export PATH="$PWD/bin:$PATH"
printf '\000\004\010' | gordon run examples/interop/calibrate.gd --link examples/interop/calibrate.c
```

前三行是校准后的 `-1.0`、`1.0`、`3.0`，最后一行是平均数 `1.0`。没有输入时只输出 `0.0`。首个样本的值是零，它仍然占一个字节。

## 让 C 编译器检查签名

```sh
mkdir -p build
gordon build examples/interop/calibrate.gd --emit-extern-header -o build/calibrate.h
cc -std=c11 -include build/calibrate.h -c examples/interop/calibrate.c -o build/calibrate.o
gordon build examples/interop/calibrate.gd --backend c --link build/calibrate.o -o build/calibrate
printf '\000\004\010' | build/calibrate
```

`--emit-extern-header` 收集所有导入声明，包括未调用的函数。单独存放这些声明的文件或库不需要 `main`。生成的原型包含 `<stdint.h>` 中的定宽类型，C++ 编译时使用 C 链接约定。把原型包含在定义所在的翻译单元里，可以及早发现类型或参数次序错误。链接器通常只匹配符号名，无法保证一个已有的 `.o` 采用了相同签名。

| Gordon 参数 | C 参数，按从左到右的次序展开 |
| --- | --- |
| `i64` | `int64_t` |
| `u64` | `uint64_t` |
| `f64` | `double` |
| `str` | `const char *`，紧跟 `int64_t` 字节数 |
| `buf` | `uint8_t *`，紧跟 `int64_t` 元素数 |
| `vec32` | `uint32_t *`，紧跟 `int64_t` 元素数 |
| `vec` | `int64_t *`，紧跟 `int64_t` 元素数 |
| `vecf` | `double *`，紧跟 `int64_t` 元素数 |

可返回 `i64`、`u64`、`f64` 或 `void`。省略返回类型等同于 `void`。例如 `extern "C" fn next_id(current: u64) -> u64;` 对应 `extern uint64_t next_id(uint64_t x_current);`，参数和返回值均保留全部 64 位。

长度在 32 位平台也是有符号 64 位，不能用 `size_t` 代替。`str` 可以包含零字节，也不保证末尾有零。需要 0 到 255 的字节值时把 `char` 转成 `unsigned char`。浮点值遵循目标的 C ABI，某些平台经过浮点寄存器时会把信号 NaN 转成静默 NaN。

**指针只在本次调用期间有效。** 实参从左到右各求值一次，数组直接借出。两个参数可以指向同一个数组，通过任意一个指针写入都会改变 Gordon 看到的值。调用方和 C 实现须共同保证以下条件。

- 只访问下标 `0 <= i < n`。不读写零长度视图，不修改字符串，不读写数组前面的元数据。
- 不保留、释放或重新分配指针，不交给异步任务，避免给可能重叠的参数添加 `restrict`。
- 经由普通 C 返回路径交还控制权。接口不支持回调、跨语言异常或跨栈帧跳转。

导入函数名必须是未限定的 Gordon 标识符。请使用应用自己的符号前缀，避免与 C 关键字、系统库和生成代码冲突。编译器会拒绝 `main`、以下划线开头的名称、`g_` 或 `gd_` 前缀等[保留符号](../compiler/extern.gd)。接口不接受泛型、可变参数、`bool`、记录、枚举、裸指针或引用返回值。对第三方库的复杂接口，先写一个遵循上表的 C 包装函数。

## 选择后端

| 构建选项 | 谁安排 C 调用 |
| --- | --- |
| `--link host.c` 或另加 `--backend llvm` | Gordon 生成带 C 调用约定的 LLVM IR，再用目标工具链生成程序 |
| `--backend c --link host.c` | Gordon 生成 C，由支持 GNU C 扩展的编译器安排调用 |
| `--backend native --link host.c` | Gordon 选择指令、安排寄存器和栈参数，再由外部汇编器与链接器完成构建 |

前两种支持[目标表](targets.md)中的全部 32 个目标。第三种支持 x86-64 与 AArch64 的 Linux 简名、musl、GNU、Android、FreeBSD、Windows、macOS，以及 RV64 的 Linux 简名、musl 和 GNU，共 17 个目标。显式指定的后端不可用时命令会报错。交叉编译时，所有目标文件和静态库必须匹配目标架构、系统和 ABI。Android 还需[配置 NDK](android.md)。

只使用自建直出模式时，编译器没有外部链接步骤，程序调用导入函数会报错。未使用的声明不影响普通直出构建。也可以先保存中间文件，再选择目标链接。

```sh
gordon build examples/interop/calibrate.gd --emit-llvm -o build/calibrate.ll
gordon link build/calibrate.ll --link examples/interop/calibrate.c -o build/from-ir
gordon build examples/interop/calibrate.gd --emit-arm64 -o build/calibrate.s
gordon link build/calibrate.s --target aarch64-linux --link examples/interop/calibrate.c -o build/arm
```

## 项目和验证

从仓库根目录创建一个可以离线复制的校准项目。以下命令假定 `gordon` 在 `PATH` 中，且已安装支持本机的 LLVM 工具链或 Zig。

```sh
gordon new calibrate
cp examples/interop/calibrate.gd calibrate/src/main.gd
cp examples/interop/calibrate.c calibrate/src/host.c
cat >>calibrate/gordon.toml <<'TOML'

[native]
sources = ["src/host.c"]
TOML
gordon -C calibrate check
printf '\000\004\010' | gordon -C calibrate run --locked
gordon -C calibrate vendor ../offline --locked
printf '\000\004\010' | gordon -C offline run --locked
```

有自带的头文件时，在同一节加 `headers = ["src/host.h"]`。路径相对于包根目录。依赖和工作区成员也可以声明自己的 C 代码，构建程序时会自动收集整个依赖图的实现。清单和锁文件的具体规则见[包管理](packages.md#锁定和缓存)。

`build`、`run`、`test`、`bench`、`install` 和 `link` 接受重复的 `--link PATH`，按给出的顺序传入本地 `.c`、`.o`、`.obj`、`.a`、`.lib` 普通文件。路径相对于 `-C` 指定的目录解析，工作区切换成员前就已确定。输入和输出必须分开。命令行文件排在清单的 C 源码之后。每次都会重新链接，`gordon.lock` 不记录命令行添加的文件和它们包含的头文件。需要离线复现时把它们和目标工具链版本一起固定。

`gordon check` 会检查声明与调用点。证明器不会信任没有 Gordon 函数体的声明。`pure fn`、契约和量词不能调用导入函数。即使传入 `--allow-io`，待证明函数只要依赖外部调用，`verify` 也会拒绝。可以用 `verify --function` 单独证明不依赖外部函数的计算部分。`export` 不允许选中的库入口依赖导入函数。即使某个调用点不可达，C 初始化代码仍可能在进入 `main` 前执行，因此包含 `[native]` 的项目不能用 `verify -o` 生成经过验证的程序。

## 核对调用约定

[自建汇编后端](../compiler/asm_extern.gd)先保存每个实参，再把指针、长度、整数和浮点数送到不同的位置。[Windows x64](https://learn.microsoft.com/en-us/cpp/build/x64-calling-convention?view=msvc-170) 的前四个位置由整数与浮点参数共享，调用方预留 32 字节。SysV AMD64、[AAPCS64](https://github.com/ARM-software/abi-aa/blob/main/aapcs64/aapcs64.rst) 和 [Windows ARM64](https://learn.microsoft.com/en-us/cpp/build/arm64-windows-abi-conventions?view=msvc-170) 分开计数。按 [RISC-V LP64D](https://riscv-non-isa.github.io/riscv-elf-psabi-doc/#risc-v-calling-conventions) 传参时，八个浮点参数寄存器用完后，继续按整数规则放置其余 `double`。

[LLVM 后端](../compiler/llvm_extern.gd)使用 [`nobuiltin`](https://github.com/llvm/llvm-project/blob/llvmorg-19.1.7/llvm/docs/LangRef.rst#L1873-L1878) 保留按符号调用的语义。[C 后端](../compiler/extern.gd)用[汇编符号名](https://gcc.gnu.org/onlinedocs/gcc/Asm-Labels.html)和易失函数指针避免把自定义实现替换成同名内置运算。

在 Linux x86-64 开发机上可用下列命令检查实际 C 调用。测试会生成头文件、编译 [C 实现](../tests/extern.c)，再对[混合长参数、别名和浮点位模式](../tests/extern.gd)检查退出码与输出。`--require-run` 会在运行器缺失时报告失败。

```sh
python3 tools/check_abi.py --imports --backend native c llvm --target x86_64-linux --require-run
```
