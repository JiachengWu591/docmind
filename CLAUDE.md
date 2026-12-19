# CLAUDE.md：docmind 的工作规则

完整设计见 `PROJECT_SPEC.md`，本文件只写必须遵守的规则和已知的坑。

## 工作方式

- 按阶段推进（P0–P7），每个阶段的任务见 `IMPLEMENTATION_PROMPTS.md`。每个阶段结束写
  `docs/reports/P*.md`，写明做了什么、数字、没做到什么。**停下来等项目所有者验收**：只有当
  `docs/DECISIONS.md` 的验收记录表里填了这个阶段的验收日期，才能开始下一阶段。
- 设计上的选择（解析方案、检索方案、阈值、部署位置、依赖）一律写进 `docs/DECISIONS.md`，并写明理由。
- 改 `PROJECT_SPEC.md` 要先问项目所有者。
- 术语："入库"只指上传之后的解析、切块、建索引；文件不进 Git 仓库，一律写"不提交进仓库"。

## 绝对不能做的事

- **不在 test 集上调参或定阈值。** 调参只用 dev 集；test 集每次发布前只跑一次。
- **用户数据不提交进仓库。** 上传的文件、问题原文、私有评测集都放在 gitignore 掉的 `data/` 下面。
  仓库里只提交逐题的编号和判定结果，以及用公开文档做的演示集。
- **日志里不记问题原文**，只记次数、耗时、费用和错误类型。
- **空间过滤必须写在检索查询里面**，不能查完再过滤。每次改检索代码，都要跑跨空间泄露测试
  （`backend/tests/test_search.py`）；加一种检索方式，就把它加进里面的 `WAYS`。改检索或回答的代码，还要跑
  `test_isolation.py`、`test_whole.py` 和 `test_pick.py`；改 `backend/answer/whole.py` 的提示词，要按 `eval/METRICS.md`
  第 17 到 20 节重新量。
- **每个 API 端点都要求登录并检查空间归属**，从 P2 的第一个端点开始。每加一个端点，就同时加上"未登录
  和跨空间访问被拒绝"的测试。
- **没有出处的回答不能返回给用户。** 出处检查失败就丢弃回答并报错。
- **不自己写密码学或认证逻辑**，用成熟的库。
- **不提交任何密钥**；大模型 API 的月费用上限写死在配置里。
- **仓库是公开的**，推上去谁都能看到，以后删了历史里也还在。举例子用自己编的，不抄课件、论文和用户的资料。
- **改了存的或发出去的东西，要同时改 `docs/PRIVACY.md`**：加表、加列、改保留时间、多发一样给外部服务都算。
  `backend/tests/test_privacy.py` 会核对，但只认得出数目和名字，意思对不对要自己看。
- **README 里的数字不手改**，一律由 `eval/verify.py` 从 `eval/rows/` 里提交的逐题结果和每天的运行汇总
  （`eval/rows/ops/`）重新生成。

## 加依赖之前

先查许可证并写进 `DECISIONS.md`。默认避开 AGPL，除非项目所有者已经决定接受。

## 已知的坑

- **中文关键词检索**：Postgres 自带的全文检索不会切中文，要么加中文分词，要么用 bge-m3 的稀疏向量。
- **坐标系**：PDF 的坐标原点在左下角，图片和网页的在左上角。统一的定义和换算只在 `backend/app/geometry.py`。一个文本块可能
  跨页，坐标存成（页码, 坐标框）的列表；PPTX 和图片的坐标都按入库时转换出的 PDF 算。
- **LibreOffice 转 PPTX**：Docker 镜像里要装中文字体（例如 Noto CJK），否则转出来的中文是方框；换字体
  或升级 LibreOffice 之后要重新抽查转换效果。
- **扫描件 OCR 很慢**：入库必须放在后台任务里，不能阻塞上传请求。
- **Docling 关掉公式识别后会丢公式**：公式区域整块变成 `<!-- formula-not-decoded -->`，文字版 PDF 也一样。
  原文在公式对象的 `orig` 字段里，输出文本块时要用它（P0 报告 §3.2）。
- **PDF 文字层可能有乱码**：字体没有 Unicode 映射的符号会抽成 U+FFFD（"�"），P0 里一张表的 ✓/✗ 全丢了。
  整页 OCR 认不回来，要把符号逐个裁出来识别（`backend/ingest/parser.py`，DECISIONS D-017）。
- **Docling 会把中文折行处接上空格**，也不会合并跨页的中文段落和表格；课件上又会把上一张的句子误接到下一张。
  `backend/ingest/docling_doc.py` 和 `join.py` 里都处理了，升级 Docling 后要重跑 `-m parsing` 的测试。
- **Windows 开发，Linux 部署**：路径用 `pathlib`，文件一律显式写 `encoding="utf-8"`；
  所有服务都在 Docker 里跑一遍再部署。
- **后端测试要有 PostgreSQL**：先用下面的命令启动测试数据库，连不上时测试会失败，不会跳过。
- **列路由要用 `iter_route_contexts`**：现在的 FastAPI 里，`app.routes` 看不到 `include_router` 加进来的路由。
  `backend/tests/test_routes.py` 靠它检查每个端点的登录和空间归属，新端点会自动被查到。
- **单元测试离线运行**：大模型和外部 API 一律用假的实现代替，只有标明为集成测试的才真的调用
  （pytest 标记 `integration`，默认不跑，要跑时用 `uv run pytest -m integration`）。
- **前端不用 `next/font/google`**：它在构建时从 Google 下载字体，大陆服务器上会失败。用系统字体栈，
  需要特定字体就放进仓库本地加载。
- **npm 在本机经常超时**：用 `npm install --registry=https://registry.npmmirror.com` 装。装完后
  `package-lock.json` 里的 `resolved` 地址要改回 `https://registry.npmjs.org/`（包和校验值一样），
  CI 依赖这个地址。
- **FlagEmbedding 的 `BGEM3FlagModel` / `FlagReranker` 不要放在在线查询路径上**：它们每次调用都先多跑
  一遍完整前向来试批大小，单个问题的耗时会翻倍（P0 报告 §4.2）。在线路径直接用 transformers。
- **CPU 上的重排序很慢**：本机 CPU 4 线程下，bge-reranker-v2-m3 重排 20 块要约 20 秒，base 版约 5.5 秒
  （P0 报告 §4.2）。改检索或部署方案时要把延迟算进去。
- **bge-m3 只在 `models` 服务里加载一份**（`backend/retrieval/service.py`），后端和 worker 都向它要向量，
  不要在别的进程里再加载（DECISIONS D-022）。它没有登录，所以不能把端口开到外面。
- **一批文字按最长的那条补齐**：给模型的文字先按长度排序，再分成小批（`backend/retrieval/bge.py` 的 `batches`）。
  不排序的话，重排 20 块要慢 2 到 4 倍。
- **模型文件**：用 `python scripts/download_models.py E:/models` 从 ModelScope 下载，会按 Hugging Face
  公布的 sha256 核对。
- **`E:/models` 和 `E:/hf-cache` 里有本项目以外的模型**（你的其他项目用的），不要清理或删除。本项目的
  模型在 `E:/models/BAAI`、`E:/models/docling`、`E:/models/paddlex`。
- **飞桨、Docling 在 Windows 上的坑**（缺 cuDNN、默认缓存在 C 盘、公式模型要 triton、Hugging Face
  下载卡住）见 `experiments/p0_parsing/README.md`。
- **LibreOffice** 装在 `E:\LibreOffice`（`E:/LibreOffice/program/soffice.exe`），不在默认的 C 盘路径。
- **C 盘空间紧**：本机 C 盘只剩约 33 GB。模型缓存（`HF_HOME`）、uv 缓存、Docker 镜像都放 E 盘。
  Docker Desktop 的磁盘 2026-12-14 已搬到 `E:\Docker\DockerDesktopWSL`，可以拉、可以构建大镜像。里面还有
  别的项目的容器和数据卷（`skypath`），不要用 `docker system prune` 之类的命令清理。
- **Docker Hub 拉镜像偶尔超时**（本机经代理跨境）：`docker compose up` 报 `timeout awaiting response headers`
  时，单独 `docker pull <镜像>` 重试，已下载的层不会重下。本机构建前端时加
  `--build-arg NPM_REGISTRY=https://registry.npmmirror.com`。

## 常用命令

```
docker compose -f setup.yml run --rm setup   # 第一次：建好 .env（密钥自己填，不提交），下载模型
docker compose up -d --wait          # 启动全部服务，后端启动时自动升级数据库
docker compose exec backend python -m app.cli create-user --admin --email <邮箱>   # 建账号，密码在提示后输入
docker compose -f backend/compose.test.yml up -d --wait   # 后端测试用的数据库（数据在内存里）
cd backend && uv sync && uv run pytest -q
# 改了表结构以后：DATABASE_URL 指向测试数据库，先 uv run alembic upgrade head，
# 再 uv run alembic revision --autogenerate -m "说明"，生成的迁移要自己看一遍
cd backend && uv run ruff check . && uv run mypy
# 真的解析器、LibreOffice 和模型（约 3 分钟）：先设 MODELS_DIR=E:/models/docling、BGE_DIR=E:/models/BAAI、
# SOFFICE=E:/LibreOffice/program/soffice.exe，再 uv run --extra ingest pytest -m parsing
# 把整个评测集入库并检查有没有漏字、位置对不对：见 eval/tools/ingest_set.py 开头
# 解析指标（算法在 eval/METRICS.md，不能照着结果改）：见 eval/tools/measure_parsing.py 开头
# 检索方案的比较和延迟：见 eval/tools/measure_retrieval.py、time_search.py 开头，和 docs/reports/P3.md §1.7
cd frontend && npm install && npm run lint && npm run typecheck && npm test
```
