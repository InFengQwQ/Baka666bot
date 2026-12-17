# 维护约定

## 干净

- 干净 = 可维护，不是什么都不动；收尾清掉临时文件、死代码、死配置。
- 仓库不放二进制、大资源、依赖（Java、Chromium、FFmpeg、NapCat、构建产物、测试样本）；能默认就默认，不多加文件或配置；配置与数据分离，本地状态不入库。
- 不打临时补丁、不加兜底；简洁优先，但不为省字砍掉必要的健壮性检查。

## 资源

- 资源放 GitHub Release，三类 tag：`replay-renderer-<ver>`、`assets-<date>`、`napcat-<ver>`。
- `assets-manifest.json` 固定 url/size/sha256，`fetch-assets.py` 拉取；启动脚本可以代拉，但要保持简单，不堆 PATH/echo。
- Docker 构建期只拉 Linux 需要的那部分。

## 文档与注释

- README 极简、面向使用者，只写跑起来的步骤；部署事实、登录、操作、已知行为写 x30a-server。
- 注释写为什么，用短语；行内注释两个空格加 `#`；不写无信息注释和大段注释块。
- 改上游代码前写清原契约，放在 commit 或代码旁，不堆文档。
- `AGENTS.md` 只写规则和判断方法，不抄清单；分支、文件、提交号这类能查的用命令查。

## 配置

- `.env`、`config/*.env`、`NapCat.Shell/` 和 `data/` 下的运行数据、缓存、数据库是本地状态，不入库（`data/baka_chat/knowledge` 这类随仓库的内容例外）。
- `.env.example` 列全所有键，同一层级的键同进同出；空值能触发默认就写空，或统一写默认值，不混用。
- 线上 compose 用 `env_file` 读 `.env`，凭据和可变配置不硬编码进 `environment`（`TZ`、`TMPDIR` 这类容器布局常量可以写死）。
- 消息里的 base64 图片（含合并转发节点）统一落 `TMPDIR`（compose 为 `/app/data/tmp`，NapCat 只读挂同一份 data）传 `file://`：OneBot 的 base64 会把反向 WS 单帧撑过 NapCat 的 50 MiB 上限直接断链；统一在 `src/outbound_filter.py` 的调用钩子里改写（`set_qq_avatar`、`upload_group_file` 这类非消息 API 不在内）。

## 提交与分支

- 一次一个方向：适配、通用修复、清理、配置各自独立；英文 conventional；Linux 专用修复算适配；改动多了重整 commit。
- `main` 只做上游镜像（每次同步 fast-forward），fork 自有、能直接跑的内容在 `baka666bot`；能上游接受的修复从 `upstream/main` 开 `upstream/<主题>`，cherry-pick 回 `baka666bot`；子模块修复单独分支；同步用 merge，不改写历史；分支在仓库外 worktree 开。
- `upstream/<主题>` 长期保留，同类修复追加到原分支，不另开；提 PR 前 rebase 到 `upstream/main`；默认不开 PR，等明确要求。`feat/*` 合入 `baka666bot` 用 `git merge --squash`，压成一个提交，分支保留。
- 钩子在 `.githooks`：clone 后 `git config core.hooksPath .githooks`；提交前对暂存的 `.py` 跑 ruff，提交信息按 conventional 校验。

## 依赖与来源

- `src/plugins/` 下四个子模块属于各自仓库，链是 根 → `MCPsDE` → `InFengQwQ`（四个都已 fork，指针只指 fork）。子模块的问题到根仓库看同一段代码，PR 提给根；其余代码属于 `MCPsDE/Baka666bot`。
- 子模块指针上移前，那个提交先推到对应远端，否则 CI 的 checkout 会失败。

## 同步与发布

- 工作流 cron 是 UTC：`Sync fork` 在 UTC 0 点和 12 点探测上游，有新提交才开/更新 PR（`chore/sync-fork`），不自动合 `baka666bot`，每次都把 `main` fast-forward 到上游；上游 NapCat 不得覆盖本地冻结的 4.18.42；`DROP_PATHS` 跟着维护，`KEEP_PATHS` 只留子模块指针；出现未登记的二进制直接失败；冲突先用三行说明再等决定。
- 镜像在 push `baka666bot` 时自动构建，tag 为构建日期加运行序号，另附 `latest`，compose 用 `latest`；x30a 由 `docker-pull.timer` 每日 00:00 拉取运行中容器的镜像（`/opt/admin/current/bin/docker-pull.sh`，关机错过时开机补跑），不自动重启；开机 `baka666bot.service` 的 `up -d` 会自动切到本地已拉的新镜像（相对上次开机拉的），换完把标签和 digest 记进部署文档；立即切换用 `sudo docker-compose -p baka666bot up -d --no-deps bot`（项目名必须显式给，否则按目录名建出 `100_bot_1`）。
- NapCat 掉线后内部重启 QQ 不带 `-q`，会停在扫码页；x30a 的 `napcat-login.timer` 每 10 分钟检测并重启 napcat 容器，容器重读 `ACCOUNT` 快速登录，不需要扫码。
- 子模块各自每周一把 `MCPsDE` 的同名分支合进 fork（4k 跟 `main`，其余跟 `baka666bot`），直接推；指针由 `Bump submodules` 每周一 UTC 2 点开 PR（`chore/bump-submodules`）更新，合 PR 才进镜像，正文列子模块换进来的提交。

## 验证与交流

- 能读代码、配置、网络定论的不实测；不反复测同一项；必须实测用真实样本；一次报告全量缺口；测完清现场。
- 用适配器或上游 API 的字段前，先读安装包里那个类的定义，字段名不靠记忆。
- 写完先从头读一遍；逻辑和字段的错读代码就能看出来，不等测试兜。
- 功能合入前开子代理，把每条入口路径走一遍（同条消息、回复、无图、参数非法），审完再提交。
- 提交前跑 `uv run ruff check`：规则集在 `pyproject.toml`（`select = ["F"]`，只忽略 `F401`/`F541`/`F841`）。
- 先说明再做，没让做的不做；不确定先问；范围一次说全；结论用事实和数字。
