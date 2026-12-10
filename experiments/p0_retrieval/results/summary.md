bge-m3（稠密 + 稀疏），256 个文本块，平均 386 字 / 243 token

| 设备 | 入库吞吐（块/秒） | 单个问题生成向量 中位数 / p95（ms） | 内存增加（MB） | 显存峰值（MB） | 加载（s） |
|---|---|---|---|---|---|
| GPU（NVIDIA GeForce RTX 4060 Laptop GPU，fp16） | 137.7 | 13.4 / 18.7 | 2245 | 1451 | 6.73 |
| CPU 14 线程 | 2.8 | 46.6 / 58.2 | 1652 | — | 5.0 |
| CPU 4 线程 | 2.2 | 51.3 / 56.5 | 1623 | — | 4.96 |

| 重排序模型 | 设备 | 20 块（ms，中位数） | 50 块（ms，中位数） | 内存增加（MB） | 显存峰值（MB） |
|---|---|---|---|---|---|
| BAAI/bge-reranker-base | GPU（NVIDIA GeForce RTX 4060 Laptop GPU，fp16） | 97 | 215 | 1550 | 972 |
| BAAI/bge-reranker-base | CPU 14 线程 | 4028 | 9668 | 1799 | — |
| BAAI/bge-reranker-base | CPU 4 线程 | 5540 | 13906 | 1758 | — |
| BAAI/bge-reranker-v2-m3 | GPU（NVIDIA GeForce RTX 4060 Laptop GPU，fp16） | 271 | 673 | 2104 | 1654 |
| BAAI/bge-reranker-v2-m3 | CPU 14 线程 | 14404 | 34933 | 2939 | — |
| BAAI/bge-reranker-v2-m3 | CPU 4 线程 | 19531 | 46647 | 2965 | — |

- BAAI/bge-reranker-base / GPU（NVIDIA GeForce RTX 4060 Laptop GPU，fp16）：「test 集每次发布可以跑几次？」排第一的块开头：'test 集只跑一次。跑完以后，不要为了让 test 上的结果好看回头改方案。做完就停，等我判题和验收。\n```\n\n**你的验收**：用判题表判完全部 test'
- BAAI/bge-reranker-base / CPU 14 线程：「test 集每次发布可以跑几次？」排第一的块开头：'test 集只跑一次。跑完以后，不要为了让 test 上的结果好看回头改方案。做完就停，等我判题和验收。\n```\n\n**你的验收**：用判题表判完全部 test'
- BAAI/bge-reranker-base / CPU 4 线程：「test 集每次发布可以跑几次？」排第一的块开头：'test 集只跑一次。跑完以后，不要为了让 test 上的结果好看回头改方案。做完就停，等我判题和验收。\n```\n\n**你的验收**：用判题表判完全部 test'
- BAAI/bge-reranker-v2-m3 / GPU（NVIDIA GeForce RTX 4060 Laptop GPU，fp16）：「test 集每次发布可以跑几次？」排第一的块开头：'test 集只跑一次。跑完以后，不要为了让 test 上的结果好看回头改方案。做完就停，等我判题和验收。\n```\n\n**你的验收**：用判题表判完全部 test'
- BAAI/bge-reranker-v2-m3 / CPU 14 线程：「test 集每次发布可以跑几次？」排第一的块开头：'test 集只跑一次。跑完以后，不要为了让 test 上的结果好看回头改方案。做完就停，等我判题和验收。\n```\n\n**你的验收**：用判题表判完全部 test'
- BAAI/bge-reranker-v2-m3 / CPU 4 线程：「test 集每次发布可以跑几次？」排第一的块开头：'test 集只跑一次。跑完以后，不要为了让 test 上的结果好看回头改方案。做完就停，等我判题和验收。\n```\n\n**你的验收**：用判题表判完全部 test'

## P0 样本文本（docling 解析结果切块，results/*-samples.json；原文不写进结果）

bge-m3（稠密 + 稀疏），256 个文本块，平均 391 字 / 100 token

| 设备 | 入库吞吐（块/秒） | 单个问题生成向量 中位数 / p95（ms） | 内存增加（MB） | 显存峰值（MB） | 加载（s） |
|---|---|---|---|---|---|
| GPU（NVIDIA GeForce RTX 4060 Laptop GPU，fp16） | 210.6 | 9.9 / 16.1 | 2246 | 1451 | 7.38 |
| CPU 4 线程 | 3.6 | 50.6 / 60.1 | 1638 | — | 4.97 |

| 重排序模型 | 设备 | 20 块（ms，中位数） | 50 块（ms，中位数） | 内存增加（MB） | 显存峰值（MB） |
|---|---|---|---|---|---|
| BAAI/bge-reranker-base | GPU（NVIDIA GeForce RTX 4060 Laptop GPU，fp16） | 29 | 213 | 1548 | 972 |
| BAAI/bge-reranker-base | CPU 4 线程 | 1614 | 8852 | 1963 | — |
| BAAI/bge-reranker-v2-m3 | GPU（NVIDIA GeForce RTX 4060 Laptop GPU，fp16） | 86 | 675 | 2103 | 1654 |
| BAAI/bge-reranker-v2-m3 | CPU 4 线程 | 5772 | 29932 | 3192 | — |

