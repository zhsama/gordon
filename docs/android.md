# 为 Android 构建程序和 C 库

Gordon 使用已经安装的 Android NDK Clang 生成命令行程序、位置无关目标文件和共享库。最低系统版本固定为 **Android 5.0（API 21）**。这是原生代码的最低版本要求，应用的 `targetSdkVersion` 和打包配置由 Android 工程管理。

| Android ABI | Gordon 的 `--target` | 传给 Clang 的 `--target` | 后端 |
|---|---|---|---|
| arm64-v8a | `aarch64-linux-android` | `aarch64-linux-android21` | LLVM、C、native |
| armeabi-v7a | `armv7-linux-androideabi` | `armv7a-linux-androideabi21` | LLVM、C |
| x86 | `i686-linux-android` | `i686-linux-android21` | LLVM、C |
| x86_64 | `x86_64-linux-android` | `x86_64-linux-android21` | LLVM、C、native |

四种目标默认使用 LLVM。可以传入表中 Clang 名称，或用 `gordon targets` 查看其他别名，包括 `armv7a-linux-androideabi` 和带 `unknown` 的三元组。其他数字后缀会报错。构建产物名和验证记录均使用表中的 Gordon 目标名。

## 工具链

设置 `ANDROID_NDK_HOME` 指向包含 `toolchains/llvm/prebuilt` 的 NDK 根目录。未设置时使用 `ANDROID_NDK_ROOT`。也可以设置优先级更高的 `GORDON_ANDROID_CLANG`，给出已经配置 Android sysroot、CRT 和 compiler-rt 的 Clang 可执行文件路径。这个变量只接受一个路径，路径中可有空格。Gordon 不会下载 NDK，也不会为这些目标使用普通的 `GORDON_CLANG`、`GORDON_CC` 或 `GORDON_ZIG`。

以下命令在仓库根目录执行，假设已配置 NDK。在安装了相同版本 NDK 的环境中重放，避免工具链更新改变可执行文件摘要。

```sh
gordon build examples/proofs/color.gd --target aarch64-linux-android -o build/color
gordon build examples/proofs/color.gd --target armv7-linux-androideabi --backend c -o build/color-arm
gordon build examples/proofs/color.gd --target x86_64-linux-android --backend native -o build/color-x64
gordon verify examples/proofs/color.gd --allow-io --target aarch64-linux-android \
    --emit-smt build/android-proof -o build/color-verified
gordon replay build/android-proof --source examples/proofs/color.gd --binary build/color-verified
```

程序使用 Bionic 和动态链接的 PIE。64 位的 `native` 路径将 Gordon 生成的 ELF 汇编与同一目标的 C 运行时交给 NDK 链接。保存的 `.ll`、`.c` 和匹配的 `.s` 可以用 `gordon link 文件 --target 目标 -o 输出` 重新链接。跨平台执行 `run` 或 `test` 时需显式指定可将程序送到 Android 设备并回传输出和退出码的 `--runner`。

## 调用 C 接口

```sh
gordon export std --locked --function vec_sort --function vec_binary_search \
    --kind shared --target aarch64-linux-android -o build/android-sort
```

导出目录含 `gordon.h`、`gordon.c` 和 `gordon.so`，共享库的 SONAME 也是 `gordon.so`。调用方按路径链接该库，并确保运行时能够按此名称加载它。示例使用已设置 `ANDROID_NDK_HOME` 的 Linux x86-64 主机。

```sh
cc="$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/linux-x86_64/bin/clang"
"$cc" --target=aarch64-linux-android21 -fPIE -pie -I build/android-sort \
    examples/interop/sort.c build/android-sort/gordon.so \
    -Wl,-z,max-page-size=16384 -Wl,-z,common-page-size=16384 -o build/sort-client
```

若应用通过 `System.loadLibrary("gordon")` 加载 JNI 库，可用 `--kind object` 生成 `gordon.o`，将它与 JNI 适配代码一起链接为 `libgordon.so`，设置同名 SONAME，按 ABI 放入 Android 工程。直接重命名现成的 `gordon.so` 不会更新已链接调用方的依赖名。Gordon 导出的是 [C ABI](interop.md)，JNI 方法仍需由应用实现。

程序和共享库对齐到 16 KiB，最终链接时检查架构、Android API 标记和加载段。可重定位目标文件还没有来自 CRT 的 API 标记，调用方需使用匹配的 Android 工具链完成链接。ARMv7 使用 softfp 调用约定和硬件浮点计算。导出库使用线程局部状态，API 21 需要 Clang 自带的模拟 TLS 支持。集成应用时还需检查其他依赖库、APK 内的 ZIP 对齐和设备加载行为。

## 复查

在安装好 NDK 的主机上，可用下列命令检查交叉编译、ABI 和 C 库。检查脚本默认不会把 Android 文件当作 Linux 程序执行。要执行它们，可用 `--runner aarch64-linux-android=/path/to/runner` 指定配置好目标环境的本地程序，并加 `--require-run`。

```sh
python3 tools/check_targets.py --targets aarch64-linux-android --bootstrap --verify
python3 tools/check_abi.py --target aarch64-linux-android --backend native c llvm
python3 tools/check_exports.py --target aarch64-linux-android
```

本仓库的交叉检查使用 Clang/LLD 19.1.7、AOSP Android 15 的 Bionic 头文件和启动代码以及对应 API 的系统库链接桩。执行时从 [AOSP 的 Android 14 运行时镜像](https://android.googlesource.com/platform/prebuilts/runtime/+/98857cec0a64b4524a3d1acfa9848dd7a8f3487b)提取真实 Bionic 加载器和系统库，在隔离的 Linux 环境中运行。x86 与 x86-64 直接使用宿主 CPU，两个 ARM 目标使用 QEMU user。四种 ABI 的 10 个后端组合均执行了应用、ABI 用例和验证过的程序。每个目标的编译器都重新生成应用与自身的中间文件，交回宿主链接后逐字节一致。另用 C 客户端实测了目标文件和共享库。

执行环境为 4 KiB 页的 Linux 内核和 API 34 系统库。API 21 指交叉链接时选择的最低版本。尚未在 API 21 系统、16 KiB 页内核、正式 NDK 安装或实体 Android 设备上验收。

参阅 Google 的 [NDK 命令行工具](https://developer.android.com/ndk/guides/other_build_systems)、[Android ABI](https://developer.android.com/ndk/guides/abis)、[最低系统版本](https://developer.android.com/ndk/guides/sdk-versions)和 [16 KB 页支持](https://developer.android.com/guide/practices/page-sizes)。
