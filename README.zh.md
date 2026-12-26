# docmind

[English](README.md)

*给一个人或一个小组用的文档问答：上传 PDF、扫描件、幻灯片和图片，用中文或英文提问，回答标出在哪份文件、第几页，点一下就打开原文那一页，引用的地方用黄色标出来。*

> **状态：v0.1.0，第一个版本，2026-12-26 发布。** 没有在线网站：装在你自己的电脑上，用你自己的 API 密钥。网页只有中文。

![一个回答和它的出处，右边是原文那一页，引用的地方标了黄](docs/images/answer.png)

[能做什么](#能做什么) · [要什么](#要什么) · [安装](#安装) · [平时怎么用](#平时怎么用) ·
[请别人一起用](#请别人一起用) · [内存不够](#内存不够) · [常见问题](#常见问题) · [效果怎么样](#效果怎么样) ·
[局限](#局限) · [隐私](#隐私) · [更新记录](CHANGELOG.md)

## 能做什么

- **读文件**：文字版 PDF、扫描件、PNG 和 JPG 图片、PPTX，每份最多 100 MB，在后台读。扫描件会识别文字，表格保留行和列。没读全的页会标出来。图片里的内容要你打开开关才会让 AI 描述。
- **回答问题**：中文、英文都行，用提问的语言回答，每个回答都写明出自哪份文件、第几页。点一下就打开原文，那个地方标黄；一段话或一张表跨了页，也会标全。
- **总结一整份文件**：写上文件名就行；看不出是哪一份时，它会反问。
- **资料里没有，就直接说没有。** 出处没有通过检查的回答，不给你看。
- **空间分开**：每个人有自己的空间，也可以建小组，用链接请别人进来。不在一个空间里的人，看不到也问不出里面的文件。
- **有上限**：所有人加起来一个月 50 元，一个人一天 100 次。
- 文件可以删，读出来的东西一起删。备份一条命令，恢复一条命令。

<p>
<img src="docs/images/group.png" width="66%" alt="小组：有谁，怎么发邀请链接">
<img src="docs/images/phone.png" width="27%" alt="手机上的样子">
</p>

不能做的：读 Word 和 Excel；记住上一个问题（每次提问都是单独的）；刷新页面以后还留着问答；几个人一起编辑。

<!-- install: start -->
## 要什么

| | 要多少 |
|---|---|
| 系统 | Windows 10/11、macOS、Linux，装好 [Docker Desktop](https://www.docker.com/products/docker-desktop/) 或者 Docker Engine 加 Compose 插件，用新的版本（试过的 Compose 是 5.5 和 5.8）。处理器是 x86-64 或 ARM64，不用显卡 |
| 内存 | **电脑最好有 16 GB。** Docker 自己至少要能用 6 GB，最好 8 GB：平时占约 2.6 GB，读扫描件时最多约 5.6 GB。只有 8 GB 的电脑很勉强，见[内存不够](#内存不够) |
| 硬盘 | 约 15 GB：模型 2.9 GB，镜像和构建缓存约 8 GB，其余留给你的文件 |
| 密钥 | 一个 [DeepSeek 的 API 密钥](https://platform.deepseek.com/api_keys)。没有也能装、能传文件，只是不能提问 |
| 钱 | 按用量付给 DeepSeek：一次提问平常约 0.006 到 0.012 元，概括一整份长文件最多约 0.05 元。程序自己有上限：所有人加起来一个月 50 元，一个人一天 100 次 |

**试过的系统**：Windows 11 加 Docker Desktop；全新的 Linux（Docker Engine 29）。**macOS 和 ARM64 没有试过。**

## 安装

命令在 Windows 的 PowerShell、macOS 和 Linux 的终端里都一样。每条命令都在 docmind 的文件夹里运行。

### 1. 拿到代码

```
git clone https://github.com/JiachengWu591/docmind.git
```

```
cd docmind
```

没有装 Git 的话，在 GitHub 页面上点 Code → Download ZIP，解压，再在终端里进入那个文件夹。

### 2. 准备设置和模型

```
docker compose -f setup.yml run --rm setup
```

它做三件事：建一个 `.env` 文件，里面的密码和 `AUTH_SECRET` 都是随机生成的；看看内存和硬盘够不够；下载模型（约 2.9 GB，来自 ModelScope，大文件都核对校验值）。中途断了就再运行一次，会接着下。

- **在国内**，把这一条换成下面这条。它还会让第 4 步从国内的地址下载安装包：

  ```
  docker compose -f setup.yml run --rm setup --china
  ```

- 在国外，ModelScope 慢的话，加 `--hugging-face`，从 Hugging Face 下载。

### 3. 填密钥

用记事本之类的程序打开 docmind 文件夹里的 `.env`，把 DeepSeek 的密钥填在 `DOCMIND_DEEPSEEK_API_KEY=` 后面，保存。`.env` 不会提交到 Git，也不要发给别人。

想让它也能回答图片里的内容，再把 `FIGURE_SERVICE=` 改成 `FIGURE_SERVICE=deepseek`：文件里的图片会发给 DeepSeek，由它写一段描述，每张约 0.002 元。空着就不发图片。

### 4. 构建

```
docker compose build backend
```

```
docker compose build
```

一共约 5 到 15 分钟，看网速，要下载约 1 GB。分成两条是为了省内存；电脑内存多，直接用第二条也行。

### 5. 启动

```
docker compose up -d --wait
```

第一次要几分钟，它还会下载数据库的镜像（约 150 MB）；以后半分钟左右。要是说 `service "check" didn't complete successfully`，就是少了什么，看这里，会用中文写清楚缺什么、怎么办：

```
docker compose logs check
```

别的服务是 `Healthy`，`check` 显示 `Exited`，这是正常的：它只在启动时检查一次，查完就结束。

### 6. 建第一个账号，它是管理员

把邮箱换成你自己的，密码在提示后输入两遍（12 个字符以上，输入时不显示）：

```
docker compose exec backend python -m app.cli create-user --admin --email you@example.com
```

打开 <http://localhost:3000>，用这个邮箱登录，传一份文件，处理完就能提问。**请用 Edge 或 Chrome。** Firefox 应该也行，没有试过；Safari 在 `http://localhost` 上不保存登录，应该登不进去，也没有试过。

别的人不用命令行：在网页上点"小组"，建一个小组，生成邀请链接发给对方。只有管理员发的链接能注册新账号。

## 平时怎么用

| 想做什么 | 命令 |
|---|---|
| 停掉，资料都留着 | `docker compose stop` |
| 再启动；改了 `.env` 以后也是这一条 | `docker compose up -d --wait` |
| 看各个服务是不是好的 | `docker compose ps` |
| 看出了什么错 | `docker compose logs --tail 50` |
| 忘了密码：生成重设的链接 | `docker compose exec backend python -m app.cli reset-link --email you@example.com` |
| 每天问了多少、多快、花了多少 | `docker compose exec backend python -m app.cli daily` |

### 备份

```
docker compose run --rm backup
```

在 `backups` 文件夹里生成一个文件，里面是数据库和上传的文件，都是同一个时刻的。docmind 不用停；备份的时候能提问，不能上传和删除文件。

- **里面有所有人的账号、文件和读出来的文字，没有加密。** 密码只有哈希。请自己保管好，存到电脑以外的地方一份。
- `.env` 里的密钥不在里面，模型也不在里面（能重新下载）。

### 恢复

先看有哪些备份：

```
docker compose run --rm restore
```

停掉、恢复、再启动，把文件名换成你的：

```
docker compose stop backend worker
```

```
docker compose run --rm restore docmind-20261219-080000.tar
```

```
docker compose up -d --wait
```

它先把整个备份核对一遍，再告诉你会换掉什么，输入 `yes` 才动手。恢复到一半出错的话，数据库还是原来的。恢复以后所有人要重新登录，密码是备份那时的。

**只恢复你自己做的备份，别人给的不要恢复**：恢复会照着备份里写的去改数据库，别人能在里面夹带别的东西。

**换一台电脑**：先照上面装到第 4 步，把备份文件放进 `backups` 文件夹，然后恢复、启动。`AUTH_SECRET` 和数据库密码不一样没有关系。

**新旧版本之间**：旧版本的备份能恢复到新版本上，启动时自动升级。新版本的备份不能恢复到旧版本上，它会直接说，不会弄坏数据。

### 升级

先备份，然后：

```
git pull
```

```
docker compose build
```

```
docker compose up -d --wait
```

数据库在启动时自动升级。升级以后不能直接退回旧版本：要退回，就用升级前的备份。

### 删除

**这会删掉所有账号、文件和问答用的数据，不能恢复。** 要留的先备份。

```
docker compose down --volumes --rmi local
```

再删掉 docmind 的文件夹，模型和备份也在里面。

## 请别人一起用

**默认只有这台电脑能打开 docmind。** 别的电脑、同一个 Wi-Fi 里的手机都连不上，数据库和模型服务连这台电脑上的别的程序也连不上。

想让别人也能打开，要自己配一个带 HTTPS 的入口：没有 HTTPS，浏览器不保存登录，谁也登不进去，密码也会在网上明着传。**不要把 `docker-compose.yml` 里的 `127.0.0.1` 去掉。** 做法是在这台电脑上再装一个转发的程序，由它收 HTTPS，转给 `http://127.0.0.1:3000`：

- **只给几个认识的人**：用 [Tailscale](https://tailscale.com/) 这样的私有网络，`tailscale serve` 会自动配好 HTTPS。外面的人连入口都看不到，最省心。
- **给整个互联网**：要有域名，能从外面访问到这台电脑，再装 [Caddy](https://caddyserver.com/)。它会自动申请证书，`Caddyfile` 里只要三行：

  ```
  docmind.example.com {
      reverse_proxy 127.0.0.1:3000
  }
  ```

然后在 `.env` 里把 `PUBLIC_URL` 改成别人要打开的地址，例如 `PUBLIC_URL=https://docmind.example.com`，再运行一次 `docker compose up -d --wait`。邀请链接和重设密码的链接都用这个地址。改了以后，`http://localhost:3000` 就不能用来登录了。

**要知道的风险：**

- 放到互联网上，谁都能看到登录页、试密码。登录有次数限制，但没有两步验证。
- 他们传的文件都存在你的电脑上，没有加密，你能看到所有文件。请他们进来之前，先给他们看[隐私说明](docs/PRIVACY.md)；登录页上也有它的链接。
- 提问的钱都算在你的密钥上，所有人加起来一个月最多 50 元。
- 电脑要一直开着；系统、Docker 和 docmind 要自己及时更新。没有人替你盯着。

试过的是 Caddy 加它自己签的证书，登录、传文件、邀请链接都正常。**真的域名、从外网访问和 Tailscale 没有试过。**

## 内存不够

实测（36 页的扫描件，一份 14 页的论文，一份幻灯片）：

| | 占用 |
|---|---|
| 刚启动，没有读过文件 | 2.6 GB |
| 正在读扫描件，最高 | 5.6 GB |
| 读完以后 | 约 5 GB；闲着 10 分钟，会自动降回 2.6 GB |
| 只给 5 GB | 能读完，慢一些 |
| 只给 4.5 GB | 读到一半被系统杀掉 |

Docker 能用的内存不到 5.5 GB 时，docmind 不启动，并告诉你原因。在 `.env` 里写 `LOW_MEMORY=yes` 可以强行启动：问答大多没有问题，读扫描件很可能中断。

**Windows**：Docker 默认能用电脑一半的内存。不够的话，在 `C:\Users\你的用户名\.wslconfig` 里写（没有这个文件就新建）：

```
[wsl2]
memory=8GB
```

保存，在 PowerShell 里运行 `wsl --shutdown`，再打开 Docker Desktop。这会停掉所有在 Docker 和 WSL 里运行的东西。

刚构建完镜像时，Docker 会把几 GB 内存当文件缓存占着，别的程序会变慢，过十来分钟自己会还。等不及也可以用 `wsl --shutdown`。

**macOS**：Docker Desktop → Settings → Resources → Memory limit。

**Linux**：Docker 能用全部内存，不用改。

电脑本身内存少的话：构建的时候关掉别的程序；一次少传几份扫描件；不用的时候 `docker compose stop`，内存就还回去了。

## 常见问题

| 看到什么 | 怎么办 |
|---|---|
| `required variable POSTGRES_PASSWORD is missing a value` | 还没有 `.env`，从第 2 步开始 |
| `service "check" didn't complete successfully` | `docker compose logs check`，里面用中文写着缺什么 |
| `port is already allocated`，或者 `ports are not available` | 3000 或 8000 被别的程序占了。在 `.env` 里改 `WEB_PORT`（`PUBLIC_URL` 里的端口也要跟着改）或者 `API_PORT` |
| 拉镜像卡住，`timeout awaiting response headers`、`TLS handshake timeout` | 连 Docker Hub 或者 ghcr.io 不稳定。再运行一次，下好的部分不会重下；还不行，要给 Docker 配代理（Docker Desktop → Settings → Resources → Proxies）或者镜像加速地址。公共的加速地址经常失效，这里不推荐具体的 |
| 构建时下载很慢 | 在国内：用 `--china` 再运行一次第 2 步，然后重新构建。PyTorch 没有换地址，仍然从官方下载，约 200 MB |
| 网页说"搜索用的模型服务没有准备好" | 刚启动时等一两分钟。一直这样，`docker compose logs models` |
| 文件一直在处理，或者说"处理时反复出错" | 多半是内存不够，见上一节。`docker compose logs worker` 能看到有没有反复重启 |
| 登录以后又回到登录页 | 地址要和 `PUBLIC_URL` 一模一样：`http://localhost:3000` 和 `http://127.0.0.1:3000` 不是一回事。Safari 应该怎么都登不进去 |
| 这台电脑上已经有一份 docmind，想再装一份 | 两个文件夹的名字一样的话，它们会用同一个数据库。第一次启动之前，在新的那份 `.env` 里去掉 `COMPOSE_PROJECT_NAME=docmind2` 前面的 `#`，再换掉两个端口 |
| 改过 `.env` 里的 `POSTGRES_PASSWORD` 以后启动不了 | 改回去：数据库只在第一次启动时记下密码 |
| 想自己生成 `AUTH_SECRET` | `docker run --rm python:3.12-slim python -c "import secrets; print(secrets.token_urlsafe(48))"` |
<!-- install: end -->

## 效果怎么样

在一套事先写好、没有给它看过的题上量过。**回答对不对、出处对不对、资料里没有时说不说没有、快慢、花费、会不会漏出别人的资料，都过了事先定的门槛；读拍屏幕的照片、还原复杂的表格，这两项没有过。** 总结整份文件差一道题没有达到自己定的要求。

具体的数字、怎么量的、哪些地方不能全信，在[英文版](README.md#results-so-far)里，由程序从逐题的结果生成，这里不抄一份。另外有一小套公开的题，[谁都能重跑](eval/tools/ask_public_demo.py)，问题、回答和判定都在仓库里。还没有真实使用的数据。

## 局限

用的时候：

- **拍屏幕的照片和复杂的表格读得不好**，问到它们时，点开原文对一眼。
- 长文件一次放不下：超过约 60 到 80 段（三十来页），总结时只看均匀挑出来的一部分，并且会写明看了多少。
- 公式读进来时可能丢掉根号和分数线，回答里的公式会跟着错。
- 文件一份一份地读。扫描件一页 5 到 10 秒。
- 登录以后不能自己改密码，要请装的人生成一个重设的链接。
- 没有试过的：macOS、ARM64、Safari、Firefox、真的域名。没有自动备份。

看效果的时候：

- 题目由 Claude 起草，用的是作者一个人的资料，作者也是主要的用户。题目可能比真的问题容易，换别人的资料不一定一样好。
- 对不对由作者一个人判，另外让一个大模型独立判一遍。两边都没发现的错，看不出来。

安全上：

- 出处检查只看引用的段落属不属于这个空间，不看回答里的每个字。真正挡住别人资料的，是写在搜索里的空间过滤，和发出去之前再查的一遍。
- 文件里如果藏着写给 AI 的话，最坏能让回答出错，不能让它做别的事。这种影响减轻了，没有消除。

## 隐私

全文在[隐私说明](docs/PRIVACY.md)，网页的登录页上也能打开。最要紧的几条：

- 文件、读出来的文字和账号都在装 docmind 的那台电脑上，没有加密，装的人都能看到。docmind 的作者什么也收不到。
- **每次提问都会把问题和这个空间的文件名清单发给 DeepSeek**，再发找到的那几段文字；总结整份文件时，发整份的文字。图片只有打开了描述才发。DeepSeek 没有写明通过 API 发的内容会不会用来训练。
- 问题和回答不保存，也不写进日志；只有你点"有用"或"没用"时勾了"允许"，才存那条问题。
- 删掉的文件马上就没有了，但以前的备份里还有。现在还不能单独删掉一个账号。

## 名字

和阿里云的"文档智能"（Document Mind，有的地方也叫 docmind）没有关系。

## 许可证

代码是 [MIT 许可证](LICENSE)。`eval/public_demo/` 里别人的文件各有各的许可证，写在旁边。
