# 分发静态软件包仓库

`gordan index` 把[本地版本仓库](packages.md#标准库和本地版本仓库)导出为一组静态文件。团队可以把整个目录放到已有的 HTTPS 静态站点。工具不会启动服务器、上传文件或查找默认源。发布者和使用者均只需现有的 Gordan 工具链和 Python 3.11+ 标准库。

## 在本地制作和核对快照

先把 `gordan` 加入 `PATH`，然后在空目录里执行下面的命令。整个过程都可离线完成。

```sh
registry="$PWD/registry"
gordan new numbers --lib
(cd numbers && gordan publish --registry "$registry")
sed -i 's/^version = "0\.1\.0"$/version = "0.1.1"/' numbers/gordan.toml
(cd numbers && gordan publish --registry "$registry")

gordan new hello
(cd hello &&
    gordan add numbers@0.1.1 --registry "$registry" &&
    gordan publish --locked --registry "$registry")

gordan index --registry "$registry" --output site
gordan index --registry "$registry" --output check-site
diff -r site check-site
```

`diff` 应无输出。相同输入和工具链下，目录名、文件权限和时间戳不影响归档字节。每个发布包都包含传递依赖，即使其他库没有单独发布也可以分发。示例的 `site/` 含以下四个文件。

```text
index.json
hello-0.1.0.tar.gz
numbers-0.1.0.tar.gz
numbers-0.1.1.tar.gz
```

`publish` 和 `index` 只接受本地目录。`index` 会核对发布包的摘要、身份、依赖边界及锁文件，全部成功后才把临时目录重命名为目标目录。目标必须在本地仓库之外且尚不存在。更新时请导出到新目录，先部署归档再切换索引，或一次切换整个目录。保留旧快照，便于复现和回退。

## 从 HTTPS 站点获取源码

下面用 `https://packages.example.org/gordan/2026-01/` 表示部署后可直接读取 `index.json` 的目录。请换成自己信任的实际地址。站点需要直接返回原始文件，避免重定向或额外压缩。

```sh
registry=https://packages.example.org/gordan/2026-01/
gordan search num --registry "$registry"
gordan new client
cd client
gordan add numbers@0.1.0 --registry "$registry"
gordan update 'numbers@^0.1.0' --registry "$registry"
gordan tree --locked
gordan build --locked
gordan install 'hello@~0.1.0' --registry "$registry" --root ../local
```

- `search` 只下载索引，在本地按名称筛选。其他三条带 `--registry` 的命令各读取一次索引，再下载一个所选版本的归档。精确版本、`^` 和 `~` 沿用[本地选择规则](packages.md#选择和固定版本)。选中版本损坏时直接失败。
- 示例更新后应看到 `numbers v0.1.1 (vendor/numbers-0.1.1)`。提交 `gordan.toml`、`gordan.lock` 和使用中的 `vendor/` 副本即可离线构建。地址和范围不会写入项目。无参数的 `update` 只刷新本地校验值。
- `update --package 名称` 或 `update --workspace` 可与版本和 HTTPS 源一起使用。同一次命令的成员共用一份已校验的下载。各成员依次独立更新，某个成员失败时保留此前已成功的成员变更。`gordan dev` 中也可以直接输入这些命令，每条命令重新选择版本。
- `install` 用本地编译器生成 `../local/bin/hello`，不会运行程序或覆盖已有文件。用 `gordan uninstall hello --root ../local` 卸载。下载文件只暂存到本次命令结束。

## 格式、信任与限制

- 只接受显式给出的 HTTPS 目录地址，使用系统信任的证书和主机名校验。地址用 ASCII 表示，不接受账号、口令、查询参数或片段。客户端直接连接，不使用代理、认证或重定向，每次阻塞网络操作的超时为 15 秒。
- `index.json` 是不超过 2 MiB 的 UTF-8 JSON 对象。`version` 为整数 `1`，`releases` 数组的每项包含 `name`、`version`、`kind`（`lib` 或 `bin`）、`size`（归档字节数）、`sha256`（归档摘要）和 `checksum`（本地发布目录中记录的源码树摘要）。两项 SHA-256 摘要均用 64 个小写十六进制字符表示。文件名固定为 `包名-版本.tar.gz`，地址不由索引指定。重复字段或同名同版本的重复记录会使整个索引无效。
- 归档上限为 16 MiB，解压后的 tar 含头部与填充最多 64 MiB。只接收单个 gzip 流内的普通文件，每包最多 1024 个文件，每份 `gordan.toml` 最多 256 KiB。顶层目录 `包名-版本` 最多 128 个字符，其下路径最多 32 段，须符合 USTAR 文件名长度限制。路径段须与[Windows 文件名规则](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file)兼容，不能用保留设备名、尾随空格或句点、不可打印字符、反斜杠、冒号、空路径段、`.` 或 `..`。不能有链接、特殊文件、重复或冲突的路径。
- 工具先检查大小和归档摘要，再在独立临时目录中解包，按本地发布规则检查源码树、包名、版本、类型、依赖和锁文件。索引和归档来自同一站点，**摘要只能帮助发现损坏，不能认证发布者或防止站点替换整个快照**。请只使用可信站点，并在运行或测试程序前审阅源码及其依赖。
