# Building Programs and C Libraries for Android

Gordon uses an installed Android NDK Clang to build command-line executables, position-independent object files, and shared libraries. The minimum OS version is fixed at **Android 5.0 (API 21)**. This sets the native code floor; your app's `targetSdkVersion` and packaging configuration remain managed by the Android project.

| Android ABI | Gordon `--target` | Clang `--target` | Backends |
| --- | --- | --- | --- |
| arm64-v8a | `aarch64-linux-android` | `aarch64-linux-android21` | LLVM, C, native |
| armeabi-v7a | `armv7-linux-androideabi` | `armv7a-linux-androideabi21` | LLVM, C |
| x86 | `i686-linux-android` | `i686-linux-android21` | LLVM, C |
| x86_64 | `x86_64-linux-android` | `x86_64-linux-android21` | LLVM, C, native |

All four targets default to LLVM. You can also pass the Clang target names from the table or aliases listed by `gordon targets`, including `armv7a-linux-androideabi` and triples containing `unknown`. Other numeric API suffixes are rejected. Build output names and verification records always use the Gordon target names from the table.

## Toolchain

Set `ANDROID_NDK_HOME` to the NDK root directory containing `toolchains/llvm/prebuilt`. If unset, Gordon falls back to `ANDROID_NDK_ROOT`. You can also set the higher-precedence `GORDON_ANDROID_CLANG` to a Clang executable preconfigured with the Android sysroot, CRT, and compiler-rt. This variable accepts a single path (which may contain spaces). Gordon never downloads the NDK and never uses `GORDON_CLANG`, `GORDON_CC`, or `GORDON_ZIG` for Android targets.

Run the following commands from the repository root with the NDK configured. Replay proofs in an environment with the same NDK version so toolchain updates do not change binary digests.

```sh
gordon build examples/proofs/color.gd --target aarch64-linux-android -o build/color
gordon build examples/proofs/color.gd --target armv7-linux-androideabi --backend c -o build/color-arm
gordon build examples/proofs/color.gd --target x86_64-linux-android --backend native -o build/color-x64
gordon verify examples/proofs/color.gd --allow-io --target aarch64-linux-android \
    --emit-smt build/android-proof -o build/color-verified
gordon replay build/android-proof --source examples/proofs/color.gd --binary build/color-verified
```

Executables link against Bionic as dynamically linked PIEs. On 64-bit targets, the `native` backend hands Gordon's generated ELF assembly and the C runtime for the same target to the NDK linker. Saved `.ll`, `.c`, and matching `.s` files can be re-linked with `gordon link <file> --target <target> -o <output>`. Cross-platform `run` and `test` require an explicit `--runner` that deploys the executable to an Android environment and returns its output and exit code.

## Calling C Libraries

```sh
gordon export std --locked --function vec_sort --function vec_binary_search \
    --kind shared --target aarch64-linux-android -o build/android-sort
```

The export directory contains `gordon.h`, `gordon.c`, and `gordon.so`, with `gordon.so` as the shared library's SONAME. Link callers against this library by path and ensure the runtime loader can resolve it under that name. The example below assumes a Linux x86-64 host with `ANDROID_NDK_HOME` set.

```sh
cc="$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/linux-x86_64/bin/clang"
"$cc" --target=aarch64-linux-android21 -fPIE -pie -I build/android-sort \
    examples/interop/sort.c build/android-sort/gordon.so \
    -Wl,-z,max-page-size=16384 -Wl,-z,common-page-size=16384 -o build/sort-client
```

If an app loads a JNI library through `System.loadLibrary("gordon")`, use `--kind object` to emit `gordon.o`, link it with your JNI glue into `libgordon.so` with a matching SONAME, and place the result in the Android project under the appropriate ABI directory. Renaming an existing `gordon.so` directly does not update the dependency name recorded in linked callers. Gordon exports a [C ABI](interop.md); JNI entry points must still be written by the application.

Executables and shared libraries are aligned to 16 KiB pages, and final linking verifies the architecture, Android API note, and load segments. Relocatable object files do not yet carry the CRT's API note, so callers must link them with a matching Android toolchain. ARMv7 uses the softfp calling convention with hardware floating-point execution. Exported libraries use thread-local state, which on API 21 relies on Clang's emulated TLS support. When integrating into an app, also check other native dependencies, APK ZIP alignment, and device loading behavior.

## Verification

On a host with the NDK installed, check cross-compilation, ABI conformance, and C exports with the commands below. The scripts do not execute Android binaries as Linux programs by default. To execute them, pass `--runner aarch64-linux-android=/path/to/runner` pointing to a local runner configured for the target environment, along with `--require-run`.

```sh
python3 tools/check_targets.py --targets aarch64-linux-android --bootstrap --verify
python3 tools/check_abi.py --target aarch64-linux-android --backend native c llvm
python3 tools/check_exports.py --target aarch64-linux-android
```

Cross-checks in this repository used Clang/LLD 19.1.7, AOSP Android 15 Bionic headers and startup files, and matching API link stubs. Execution used the real Bionic dynamic loader and system libraries extracted from the [AOSP Android 14 runtime image](https://android.googlesource.com/platform/prebuilts/runtime/+/98857cec0a64b4524a3d1acfa9848dd7a8f3487b) inside an isolated Linux environment, running x86 and x86-64 directly on the host CPU and both ARM targets under QEMU user-mode emulation. All 10 backend combinations across the four ABIs executed applications, ABI tests, and verified binaries. Each target compiler regenerated intermediate files for both the application and itself, re-linked on the host byte-for-byte identically. C clients also tested both object files and shared libraries.

That test environment ran on a 4 KiB-page Linux kernel with API 34 system libraries; API 21 is the minimum target version selected during cross-linking. Validation has not yet been performed on an API 21 system, a 16 KiB-page kernel, an official NDK installation, or physical Android hardware.

See Google's documentation on [NDK command-line builds](https://developer.android.com/ndk/guides/other_build_systems), [Android ABIs](https://developer.android.com/ndk/guides/abis), [minimum SDK versions](https://developer.android.com/ndk/guides/sdk-versions), and [16 KB page size support](https://developer.android.com/guide/practices/page-sizes).
