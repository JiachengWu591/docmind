# 决策记录

每个设计上的选择都记在这里：选了什么、为什么、依据是哪份报告。按编号往下追加，不改已有的条目；
推翻以前的决定时，新开一条，并写明它取代了哪一条。

格式：

```
## D-编号  标题（日期）
- 决定：
- 理由：
- 依据：docs/reports/P*.md
- 状态：提议 / 已验收（验收人，日期）
```

## 阶段验收记录

| 阶段 | 验收日期 | 备注 |
|---|---|---|
| P0 可行性 | 2026-12-10 | D-001 至 D-005 已定；Docker 和 CI 验证通过。带到后面的：买服务器和提交备案（D-005，越早越好）、Docker 磁盘搬到 E 盘、图片描述 P2 开始前定（D-003 第 5 条）、重排序 P3 定（D-004 第 4 条） |
| P1 评测集 | | |
| P2 解析 | | |
| P3 检索与回答 | | |
| P4 安全 | | |
| P5 上线 | | |
| P6 试用（自己连续用满 2 周） | | |
| P7 知识图谱（可选） | | |

## 待定的决定

- D-001 资料范围：**已定**（你 2026-12-10 确认，见下方 D-001）。公开演示集选哪几份文档：**已定**，见 D-010
- D-002 依赖的许可证清单和代码许可证：**已定**，代码用 MIT（你 2026-12-10 定，见下方 D-002）
- D-003 解析方案（OCR、版面、表格、图片）：**已定**（你 2026-12-10 按提议定，见下方 D-003）。只剩第 5 条
  图片描述用什么，P2 开始前定，定了另开一条
- D-004 检索方案（向量库、中文关键词检索、embedding、重排序）：**已定**（你 2026-12-10 按提议定，见下方 D-004）。
  第 4 条重排序怎么做，P3 在 dev 集上定，定了另开一条
- D-005 部署位置：**已定**（你 2026-12-10 按推荐定，见下方 D-005）。买哪家、什么时候买还要你定
- D-006 答案正确率和引用准确率的判定规则，以及大模型第二评分人用哪个模型、怎么提示：P1 定
- D-007 拒答阈值：P3 在 dev 集上定，定下后冻结
- D-008 认证方案（用哪个认证库、会话还是 token）：P2 开始前定，因为后端认证从 P2 的第一个端点就要用
  （PROJECT_SPEC §6）
- D-009 空间和成员的规则（个人空间和小组空间、一个人能属于几个空间、谁能删除小组里的资料）：P2 开始前定，
  因为 P2 要建这些数据模型
- D-010 评测集的格式、切分和公开演示集：**已定**（你 2026-12-11 按提议定，见下方 D-010）。公开演示集的 21 道题
  你已审阅（2026-12-11，没有删改）

---

## D-001  资料范围（2026-12-10）

- 决定：
  1. 范围按 PROJECT_SPEC §2：自己的课件、笔记、读过的论文，以及公开许可的文档；**不用毕设和导师课题的资料**。
  2. P0 的样本（`data/samples/`）都在范围内：5 张课件照片（手机拍屏幕上的课件）、3 份课程 Interim Report、
     5 份课件 PDF、5 张课件截图（P0 报告 §3.1）。其中 3 份 Interim Report 是课程发的范例，不是毕设或导师
     课题的资料（你 2026-12-10 确认）。
  3. 课程资料不是公开许可的，只能用在私有评测集里（放在 `data/` 下，不提交进仓库），不能放进
     `eval/public_demo/`。公开演示集另选公开许可的文档，P1 时记下来源和许可证。
  4. P1 写评测集时如果加进新的一类资料（例如笔记、论文），先确认它不含毕设和导师课题的内容。
- 理由：项目书和 PROJECT_SPEC §2 已经定了范围，这里只记录 P0 实际用到的样本都在范围内。
- 依据：PROJECT_SPEC §2；docs/reports/P0.md §3.1
- 状态：已验收（项目所有者，2026-12-10）

## D-002  依赖的许可证清单和本项目代码许可证（2026-12-09）

- 决定：
  1. 下表里标"可用"的依赖都可以直接用；**PyMuPDF 不用**（AGPL）；图片转 PDF 用 Pillow，不用 img2pdf（LGPL）；
     MinerU 如果要测，先读它的附加条款。
  2. 本项目代码许可证：**MIT**（你 2026-12-10 定）。全文在仓库根目录的 `LICENSE`，`backend/pyproject.toml`
     和 `frontend/package.json` 里也写了 `MIT`。代码许可证不覆盖 `eval/public_demo/` 里的第三方文档，
     它们保留各自的许可证。
- 理由：所有候选依赖都是宽松许可证（MIT、BSD、Apache-2.0、PostgreSQL License），选 MIT 不会和任何依赖冲突，
  也最简单。LibreOffice 只作为外部程序调用来转换格式，不和本项目代码链接，它的许可证对本项目代码没有要求。
  psycopg 是 LGPL-3.0，作为不修改的依赖使用没有问题；不想碰 LGPL 就换 asyncpg（Apache-2.0）。
- 依据：PyPI、npm、Hugging Face 上的许可证元数据，以及 GitHub 上的 LICENSE 文件，2026-12-09 查询；
  docs/reports/P0.md §2
- 状态：已验收（项目所有者，2026-12-10）。以后加依赖照样先查许可证，追加到下表

| 部分 | 候选 | 许可证 | 结论 |
|---|---|---|---|
| 骨架·后端 | fastapi、uvicorn、pytest、httpx2、ruff、mypy | MIT、BSD-3、MIT、BSD-3、MIT、MIT | 可用，已加入 |
| 骨架·前端 | next、react、typescript、eslint、vitest | MIT、MIT、Apache-2.0、MIT、MIT | 可用，已加入 |
| 格式转换 | LibreOffice（headless，外部程序） | MPL-2.0 | 可用 |
| 格式转换 | Pillow（图片转 PDF） | MIT-CMU | 可用 |
| 格式转换 | img2pdf | LGPL-3.0 | 不用，改用 Pillow |
| 格式转换 | python-pptx（如需直接读 PPTX） | MIT | 可用 |
| 文字层 | pypdfium2 | Apache-2.0 / BSD-3 | 可用 |
| 文字层 | pdfplumber、pdfminer.six | MIT | 可用 |
| 文字层 | **PyMuPDF** | **AGPL-3.0**（或付费商业许可） | **不用** |
| OCR、版面、表格 | docling、docling-ibm-models | MIT | 可用 |
| OCR、版面、表格 | Docling 模型（docling-models、docling-layout-heron） | CDLA-Permissive-2.0、Apache-2.0 | 可用 |
| OCR、版面、表格 | paddleocr、paddlex、paddlepaddle | Apache-2.0 | 可用 |
| OCR、版面、表格 | PaddleOCR-VL 模型 | Apache-2.0 | 可用 |
| OCR、版面、表格 | rapidocr、easyocr（Docling 可选的 OCR 引擎） | Apache-2.0 | 可用 |
| OCR、版面、表格 | MinerU（可选候选） | Apache-2.0 加附加条款 | 要测的话先读附加条款 |
| 检索 | PostgreSQL、pgvector | PostgreSQL License | 可用 |
| 检索 | zhparser、pg_jieba（Postgres 中文分词） | PostgreSQL 风格许可证、BSD-3 | 可用 |
| 检索 | Qdrant、qdrant-client | Apache-2.0 | 可用 |
| 检索 | jieba、rank-bm25 | MIT、Apache-2.0 | 可用 |
| 模型 | bge-m3 | MIT | 可用 |
| 模型 | bge-reranker-v2-m3 | Apache-2.0 | 可用 |
| 模型 | bge-reranker-base、bge-reranker-large | MIT | 可用 |
| 模型运行 | FlagEmbedding、sentence-transformers、transformers、torch | MIT、Apache-2.0、Apache-2.0、宽松许可证组合 | 可用 |
| 数据库驱动 | psycopg | LGPL-3.0 | 可用（不修改它）；或换 asyncpg |
| 数据库驱动 | asyncpg、SQLAlchemy | Apache-2.0、MIT | 可用 |
| 后台任务 | procrastinate（基于 Postgres）、rq、arq | MIT、BSD-2、MIT | 可用 |
| 认证 | fastapi-users、Authlib | MIT、BSD-3 | 可用（选哪个见 D-008） |
| 前端 | pdf.js（pdfjs-dist） | Apache-2.0 | 可用 |
| 部署 | Caddy（HTTPS 反向代理） | Apache-2.0 | 可用 |
| 外部 API | DeepSeek API、视觉语言模型 API、openai SDK | 服务条款（SDK 是 Apache-2.0） | 选定后读数据使用条款 |
| P0 解析对比（只在 `experiments/p0_parsing/`） | Docling 环境：110 个包，没有 GPL/LGPL/许可证不明的 | — | 可用 |
| P0 解析对比（只在 `experiments/p0_parsing/`） | 飞桨环境里间接带进来的 crc32c、cssutils、encutils、python-bidi | LGPL（v2+ 或 v3+） | 本机实验可用；如果后端选 PaddleOCR，要再看能不能去掉 |
| P0 解析对比（只在 `experiments/p0_parsing/`） | nvidia-cudnn-cu12、nvidia-cublas-cu12（飞桨在 Windows 上用 GPU 必需） | NVIDIA 专有许可（允许再分发） | 只在本机实验用；服务器上用 CPU 时不涉及 |
| P0 测速（只在 `experiments/p0_retrieval/`） | FlagEmbedding 带进来的 datasets、accelerate、peft、ir-datasets、sentencepiece、protobuf；以及 psutil | Apache-2.0、Apache-2.0、Apache-2.0、MIT、Apache-2.0、BSD-3；BSD-3 | 可用，已加入测速环境，不进后端 |
| P1 评测集工具（`eval/`） | pypdfium2 5.15（数 PDF 页数；以后标注工具用它渲染页面） | BSD-3 / Apache-2.0；随包分发的 PDFium 及其依赖库（FreeType、libjpeg-turbo、libpng、zlib、ICU、lcms、OpenJPEG 等）都是宽松许可证，FreeType 是 FTL 和 GPLv2 二选一，按 FTL 用 | 可用，已加入 `eval/`（2026-12-11） |
| P1 评测集工具（`eval/`，只在开发和 CI 里用） | pytest、ruff、mypy，以及间接带进来的 pluggy、iniconfig、pygments、colorama、packaging、pathspec、librt、ast-serialize、mypy-extensions、typing-extensions | MIT、MIT、MIT；MIT、MIT、BSD-2、BSD-3、Apache-2.0 或 BSD-2、MPL-2.0、MIT、MIT、MIT、PSF-2.0 | 可用，已加入（2026-12-11 按安装包的元数据查） |

---

## D-003  解析方案（2026-12-10）

- 决定：
  1. **v0.1.0 全部用 Docling 解析**：文字版 PDF（包括 PPTX 转出的 PDF）读文字层，表格用 TableFormer，
     扫描件和图片用 RapidOCR。它是三个方案里唯一能在没有 GPU 的服务器上跑得动的：不开公式识别时，CPU 上
     每页 3–5 s。**服务器上关掉公式识别**（开着的话一页公式要 36–245 s），但公式不能丢：Docling 默认把公式
     区域整块换成 `formula-not-decoded`，P2 要改用它在 `orig` 字段里留下的原文（文字层或 OCR 出的文字），
     报告 §3.2 验证过。
  2. **文字层里有乱码的页，改用 OCR 重新解析**：文字层抽出 U+FFFD（"�"）时，说明 PDF 字体没有 Unicode
     映射。P0 的 223 页里只有 1 页，但丢的恰好是消融表里全部的 ✓/✗。能不能靠 OCR 认回来，P2 实现时验证。
  3. **PaddleOCR-VL 留作扫描件和截图的升级选项**，先不进 v0.1.0。它在扫描件、表格和截图上的质量明显最好，
     但要 GPU（显存峰值 6.1 GB），CPU 上一页要 124 s。要不要用，看部署位置（D-005）和 P1、P2 的数字：
     如果评测里扫描件和截图的题答错得多，再考虑在本机 GPU 上加一个专门解析扫描件的后台任务。
  4. **不用 PP-StructureV3**：文字版 PDF 它也做 OCR，会丢连字和单词间的空格，有一张表两行并成了一格；
     扫描件上不如 PaddleOCR-VL；CPU 上一页约 100 s。
  5. **图片描述还没有方案**：三个方案对示意图、照片都只保留成图片，不给文字描述。P2 开始前定，候选是
     本地通用视觉模型或视觉语言模型 API（后者要写进隐私说明）。
- 理由：大部分资料是文字版 PDF，在这类资料上 Docling 读文字层，正文一字不差，表格数值抽查全对，而且
  在 CPU 上也快；扫描件质量的差距真实存在，但要 GPU 才能补上，先用评测数字说明值不值得。
- 依据：docs/reports/P0.md §3。P0 只对比了本地方案（Docling、PP-StructureV3、PaddleOCR-VL），没测视觉语言
  模型 API（你 2026-12-10 定）
- 状态：已验收（项目所有者，2026-12-10）。第 5 条只定了"P2 开始前定"，具体方案还没定

## D-004  检索方案（2026-12-10）

- 决定：
  1. 向量库用 **Postgres + pgvector**，不用 Qdrant。
  2. embedding 用 **bge-m3**，稠密向量存 `vector(1024)`，稀疏向量存 `sparsevec`，用稀疏向量做中文关键词检索。
     如果稀疏向量在精确词（课程代号、公式符号、人名）上表现差，再加 zhparser 中文分词。
  3. 空间过滤写在同一条 SQL 里，另外考虑用行级安全（RLS）兜底。
  4. 重排序：**部署在没有 GPU 的服务器上时，不用 bge-reranker-v2-m3**（CPU 上重排 20 块要 14–20 秒）。
     重排序怎么做留到 P3 定，在 dev 集上同时看效果和延迟。候选：CPU 上用 base 版、减少候选块数、
     ONNX/int8、托管 API、不做重排序。
- 理由：单库让删除一致、隔离和备份都简单，适合一个人运维；CPU 上重排序的实测延迟见报告。
- 依据：docs/reports/P0.md §4
- 状态：已验收（项目所有者，2026-12-10）。第 2 条的稀疏向量和第 4 条的重排序，P3 用 dev 集上的对照实验确认

## D-005  部署位置（2026-12-10）

- 决定：
  1. **主方案：中国大陆云服务器，4 核 8 GB，没有 GPU，包年。** 2 核 4 GB 放不下 bge-m3、重排序模型、Postgres、
     前后端和后台任务。
  2. **尽早买、尽早提交个人 ICP 备案**，和 P1–P4 的开发同时办，P5 上线前办完。备案要一个已实名认证的域名；
     腾讯云还要求服务器包年包月满 3 个月。
  3. **过渡方案**：到 P5 备案还没批下来，先按月租一台香港轻量服务器上线，批下来再迁回大陆。
  4. 学校服务器只适合同学在校内试用，不当主方案（端口和域名不一定能开，毕业后不能用）。
  5. 服务器没有 GPU，所以解析用 Docling 的 CPU 流程（D-003），重排序不用 bge-reranker-v2-m3（D-004）。
  6. 买哪家（腾讯云、阿里云）、什么时候买，由你定，钱由你付。下单前最好按小时租一台同款机型，跑一遍
     `experiments/p0_retrieval/bench.py` 和 Docling 的 CPU 解析，拿到准确数字。
- 理由：大陆服务器国内访问最快，4C8G 包年价格（腾讯云轻量通用型年付 2499 元，2026-12-09 查）比香港便宜；
  备案要 3–22 个工作日，但可以和开发同时进行，不卡进度。香港不用备案、当天能上线，但更贵，晚高峰会丢包，
  只作过渡。
- 依据：docs/reports/P0.md §5（价格和备案时间的来源都在那里），§3.2、§4.2；PROJECT_SPEC §8
- 状态：已验收（项目所有者，2026-12-10）。买哪家、什么时候买还没定

## D-010  评测集的格式、切分和公开演示集（2026-12-11）

- 决定：
  1. **格式**按 `eval/FORMAT.md`：一个评测集一个目录，五个 JSONL 文件（文档登记、问答题、拒答题、OCR 标注、
     表格标注）。文档登记 sha256，文件换了校验就报错。问答题的答案位置可以有几处：除"综合"题外，检索到
     任何一处都算命中（PROJECT_SPEC §5 的 Recall@5 规则）。
  2. **切分**：问答题和拒答题按种子 `20261210` 切成 dev 40% / test 60%。每题的位置由
     `sha256("20261210:<编号>")` 决定，按（题型, 语言）分层。冻结后写锁文件 `eval/locks/*.json`
     （只有编号、数量和哈希，没有题目原文），`eval/tests/test_frozen.py` 检查评测集和锁文件一致。
  3. **不切分的**：OCR 和表格标注只用来测解析指标，不拿来调参；公开演示集只有约 20 题，只用来演示和复现，
     不拿来调参。
  4. **OCR 标注页**只用截图和拍屏照片（各 10 张），不用纸质扫描件（你 2026-12-11 说明，见 P1 报告 §5）。
  5. **公开演示集**用 4 份公开许可的文档：I2ML 课件一份（CC BY 4.0）、Adaptive-RAG 论文（CC0，去掉了
     第 15 页）、一篇中文论文（arXiv:2512.18979，CC BY 4.0），以及 Adaptive-RAG 表 7 的一张截图（CC0）。
     你 2026-12-11 同意下载前三份，不用维基百科那份（CC BY-SA）。来源、许可证和改动见
     `eval/public_demo/README.md`。
- 理由：私有评测集不能提交，所以冻结靠提交只含编号和哈希的锁文件；切分只取决于种子和编号，换机器、
  换 Python 版本都能复现。公开演示集的四份文档分别覆盖课件、英文表格、中文无框线表格和截图里的表格，
  许可证都允许再分发和修改。
- 依据：docs/reports/P1.md §1–§4
- 状态：已验收（项目所有者，2026-12-11）。公开演示集的 21 道题已审阅（2026-12-11，没有删改），冻结不变
