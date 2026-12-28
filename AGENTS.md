# 发布约束

- 每次正式发布公开版 GitHub Release 或新版飞牛 FPK 前，在仓库根目录执行 `python scripts/prepare_release.py`。默认以本地和 GitHub `origin` 的最高正式标签为基准，自动递增补丁版本。指定主版本或次版本时使用 `--version vX.Y.Z`，新版本必须高于已存在的正式标签。
- 同一次发布的源码、容器镜像、x86 FPK 和 ARM FPK 共用一次版本递增。使用 `python scripts/prepare_release.py --check vX.Y.Z` 校验版本字段，提交后创建 `vX.Y.Z` 标签，从该标签构建全部交付物。临时测试包或重新验证同一个标签时，沿用该标签的版本。
- 更新 `CHANGELOG.md`。推送标签后验证 GHCR 版本镜像的两个架构，再创建 GitHub Release。只有用户明确要求保持版本号重发时，才允许替换已发布版本。保留旧提交与本地旧包，核对远端标签和镜像摘要，再从新标签构建和验证全部交付物。
- 飞牛 FPK、飞牛打包目录和开发者证书、私钥及证书请求仅保存在本地。生成两个架构的签名包并验证后，向用户交付本地文件。公共仓库和 GitHub Release 只发布公开源码及镜像。
