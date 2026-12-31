# 生成 macOS 命令行程序

`x86_64-macos` 和 `aarch64-macos` 默认使用自建后端。Gordon 自己生成指令、写出 Mach-O 文件并计算 ad hoc 签名。构建这些程序无需本机安装 Xcode、Zig 或链接器。成品按架构分发，运行时使用系统的 `libSystem`。

```sh
gordon build examples/language/events.gd --target x86_64-macos -o events-intel
gordon build examples/language/events.gd --target aarch64-macos -o events-arm
```

低层编译器的对应选项是 `gordonc --emit-x86_64-macho` 和 `gordonc --emit-arm64-macho`。要检查汇编或调用外部工具链，请使用[汇编输出和独立链接](targets.md)或选择 `--backend llvm`。直接生成的文件声明最低系统版本为 macOS 11.0。外部工具链可能选择更高的部署版本。

## 调用和装载

- [x86-64 编码器](../compiler/x64_encode.gd)按 System V 顺序使用 RDI、RSI、RDX、RCX、R8、R9，后续参数从栈传递。[ARM64 编码器](../compiler/a64_frame.gd)使用 x0 至 x7，保留 x18，并在 x29 维护帧记录。两种架构均在调用点将栈对齐到 16 字节。参见 Apple 的 [ARM64 调用约定](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms)。
- 编译器内部用 64 位字传参，包括浮点数的原始位和用于检查终止性的参数。其他语言应通过 [C ABI 导出](interop.md)调用公开函数。
- [Mach-O 写出器](../compiler/macho.gd)把应用指令和字面量放在运行时代码之前。应用变大时，运行时代码和数据按相同的页数移动，保留相对引用。全局变量位于零初始化区，按需单独移动 `__LINKEDIT`。文件中的入口、符号、重定位、导出和签名均按最终位置写入。参见 Apple 的 [Mach-O 定义](https://github.com/apple-oss-distributions/cctools/blob/main/include/mach-o/loader.h)。
- [运行时构建脚本](../runtime/macos.py)根据动态绑定表核对每个导入跳板的偏移。固定版本的 Zig 生成 ARM64 模板时会留下重复的零偏移，脚本在生成快照时修正它们。这使依赖[按需绑定的加载器](https://github.com/apple-oss-distributions/dyld/blob/dyld-852.2/src/ImageLoaderMachOCompressed.cpp#L1641-L1669)可以区分各个导入函数。

[签名实现](../compiler/codesign.gd)按 4096 字节分页计算 SHA-256，写入 `LC_CODE_SIGNATURE` 指向的 CodeDirectory。格式可对照 [XNU 定义](https://github.com/apple-oss-distributions/xnu/blob/main/osfmk/kern/cs_blobs.h)和 [LLD 19.1.7](https://github.com/llvm/llvm-project/blob/llvmorg-19.1.7/lld/MachO/SyntheticSections.cpp)。ad hoc 签名用于核对内容，不能证明发布者身份。工具链没有使用 Developer ID 签名或提交 Apple 公证。对外分发应用时仍需满足目标机器的系统策略。

## 重建与复核

普通构建直接读取[两种架构的运行时快照](../runtime/macos.json)。维护者修改共用运行时后，用固定的 Zig 0.17.1 执行 `python3 runtime/macos.py --update`，然后执行 `./build.py`。在 Linux x86-64 上可运行以下检查。

```sh
python3 runtime/macos.py --check
python3 tools/check_targets.py --backend native --targets x86_64-macos aarch64-macos --bootstrap --verify
python3 tools/check_abi.py --backend native --target x86_64-macos aarch64-macos
```

[独立格式测试](../tests/test_macho.py)检查两个架构的装载命令、跨页寻址、导入与导出、全局存储和签名。在 Linux 上，平台矩阵能构建两个架构的程序和编译器并核对格式，不能运行系统自带的 dyld。尚未在 macOS 真机验证装载、系统调用和自举。在对应 macOS 主机上解压工具包后，可用 `python3 tools/check_host.py --verify` 复查应用、工具链和自举。
