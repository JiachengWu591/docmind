# docmind

[中文](README.zh.md)

*Document Q&A for one person or a small group: upload text PDFs, scans, slides and images, ask
questions, and get answers that cite the file and page. Click a citation to open the page with the cited region
highlighted.*

> **Status: v0.1.0, the first version, released on 2026-12-26.** There is no hosted version: docmind runs on
> your own computer with Docker, with your own API key. The web page is in Chinese only.

![An answer with its sources, and the page of the original with the place it comes from marked](docs/images/answer.png)

[What it does](#what-it-does) · [What you need](#what-you-need) · [Install](#install) ·
[Day to day](#day-to-day) · [Letting others in](#letting-others-in) · [Results](#results-so-far) ·
[Limits](#known-limits) · [Privacy](#privacy) · [Changes](CHANGELOG.md)

## What it does

- **Reads** text PDFs, scanned PDFs, PNG and JPG images and PPTX slides, up to 100 MB each, in the
  background: the text, scans with OCR, and tables with their rows and columns. A page that could
  not be read in full is marked as such. Pictures are described by a model only if you switch that
  on.
- **Answers** questions in Chinese or English, in the language of the question, and names the file
  and the page of every source. Click one, and the original opens with the place marked, also when
  a paragraph or a table goes on over a page break.
- **Summarizes** a whole file if you name it, and asks which one you mean if that is not clear.
- **Says so** when your files do not contain the answer. An answer whose sources do not pass a
  check is not shown at all.
- **Keeps spaces apart.** Everybody has a space of their own, and can start groups and invite
  others with a link. Nobody sees or finds files of a space they are not in.
- **Stays within limits**: ¥50 a month for everybody together and 100 questions a day for one
  person.
- Files can be deleted, with everything made from them. One command makes a backup, one restores it.

<p>
<img src="docs/images/group.png" width="66%" alt="A group: who is in it, and links that let others in">
<img src="docs/images/phone.png" width="27%" alt="The same page on a phone">
</p>

What it does not do: read Word or Excel files, remember the question before (each one stands
alone), keep questions and answers after the page is loaded again, or let two people edit anything.

<!-- install: start -->
## What you need

| | How much |
|---|---|
| System | Windows 10/11, macOS or Linux with [Docker Desktop](https://www.docker.com/products/docker-desktop/) or Docker Engine with the Compose plugin, in a recent version (tried with Compose 5.5 and 5.8). An x86-64 or ARM64 processor; no graphics card |
| Memory | **A computer with 16 GB.** Docker itself has to be allowed 6 GB, better 8: docmind takes about 2.6 GB when nothing happens and up to 5.6 GB while it reads a scan. 8 GB in the whole computer is hardly enough, see [not enough memory](#not-enough-memory) |
| Disk | About 15 GB: 2.9 GB of models, about 8 GB of images and build cache, the rest for your files |
| Key | One [DeepSeek API key](https://platform.deepseek.com/api_keys). Without it docmind starts and takes files, but answers nothing |
| Money | You pay DeepSeek for what you use: usually ¥0.006 to ¥0.012 a question, at most about ¥0.05 for a summary of a long document. docmind stops at ¥50 a month for everybody together, and at 100 questions a day for one person |

**Tried on**: Windows 11 with Docker Desktop, and a fresh Linux (Docker Engine 29). **Not on macOS, and not on ARM64.**

The web page and the messages are in Chinese only.

## Install

The commands are the same in PowerShell on Windows and in a terminal on macOS and Linux. Run all of them in the folder of docmind.

### 1. Get the code

```
git clone https://github.com/JiachengWu591/docmind.git
```

```
cd docmind
```

Without Git: Code → Download ZIP on GitHub, unpack it, and go to that folder in the terminal.

### 2. Settings and models

```
docker compose -f setup.yml run --rm setup
```

This makes `.env` with a random password and a random `AUTH_SECRET`, looks whether there is enough memory and disk, and downloads the models (about 2.9 GB, from ModelScope; the checksum of every large file is verified). If it is interrupted, run it again and it goes on.

- **In mainland China** run this instead. Step 4 then also downloads from addresses there:

  ```
  docker compose -f setup.yml run --rm setup --china
  ```

- Where ModelScope is slow, add `--hugging-face` to download the models from Hugging Face.

### 3. Your key

Open `.env` in the folder of docmind with a text editor, write your DeepSeek key after `DOCMIND_DEEPSEEK_API_KEY=` and save. Git ignores `.env`; do not give it to anybody.

To ask about what is in pictures too, change `FIGURE_SERVICE=` to `FIGURE_SERVICE=deepseek`: pictures in documents are then sent to DeepSeek, which describes them for about ¥0.002 each. Left empty, no picture is sent.

### 4. Build

```
docker compose build backend
```

```
docker compose build
```

About 5 to 15 minutes in all, depending on your connection; it downloads about 1 GB. Two commands need less memory at a time than one; with plenty of it the second alone will do.

### 5. Start

```
docker compose up -d --wait
```

The first time takes a few minutes, as it also downloads the image of the database (about 150 MB); later about half a minute. If it says `service "check" didn't complete successfully`, something is missing, and this says what (in Chinese):

```
docker compose logs check
```

`check` showing `Exited` while the others are `Healthy` is as it should be: it looks once and is done.

### 6. The first account, an administrator

Write your own address. It asks for the password twice (12 characters or more, not shown while you type):

```
docker compose exec backend python -m app.cli create-user --admin --email you@example.com
```

Open <http://localhost:3000>, log in, upload a file, and ask once it has been read. **Use Edge or Chrome.** Firefox should work but was not tried. Safari, not tried either, is said not to keep a login on `http://localhost`.

Nobody else needs the command line: click 小组 (groups) on the page, make a group, and send somebody an invitation link. Only an administrator's links let new accounts register.

## Day to day

| To | Run |
|---|---|
| stop it and keep everything | `docker compose stop` |
| start it again, also after a change in `.env` | `docker compose up -d --wait` |
| see whether every service is well | `docker compose ps` |
| see what went wrong | `docker compose logs --tail 50` |
| get a link for a forgotten password | `docker compose exec backend python -m app.cli reset-link --email you@example.com` |
| see how many questions each day, how fast, how much | `docker compose exec backend python -m app.cli daily` |

### Back up

```
docker compose run --rm backup
```

This makes one file in `backups`, with the database and the uploaded files as they are at one moment. docmind may be running: meanwhile people can ask, but not upload or delete.

- **It holds everybody's accounts, files and the text read from them, and is not encrypted.** Passwords are only there as hashes. Keep it safe, and keep a copy somewhere else than on this computer.
- The keys in `.env` are not in it. Neither are the models, which can be downloaded again.

### Restore

See which backups there are:

```
docker compose run --rm restore
```

Stop, restore, start, with the name of your file:

```
docker compose stop backend worker
```

```
docker compose run --rm restore docmind-20261219-080000.tar
```

```
docker compose up -d --wait
```

It checks the whole backup first, says what will be replaced, and does it when you type `yes`. If anything goes wrong on the way, the database is still the old one. Afterwards everybody logs in again, with the password of that time.

**Only restore backups that you made yourself, never one that somebody gives you**: a restore does in the database what the backup says, and somebody else could have put something into it.

**On another computer**: install up to step 4, put the backup into the folder `backups`, then restore and start. Another `AUTH_SECRET` and database password do no harm.

**Between versions**: a backup of an older version can be restored into a newer one, which brings it up to date when it starts. The other way round it refuses, and changes nothing.

### Upgrade

Back up first. Then:

```
git pull
```

```
docker compose build
```

```
docker compose up -d --wait
```

The database is brought up to date at the start. There is no way back but the backup you made before.

### Delete

**This deletes all accounts, files and everything made from them, for good.** Back up first what you want to keep.

```
docker compose down --volumes --rmi local
```

Then delete the folder of docmind. The models and the backups are in it.

## Letting others in

**Only this computer can open docmind.** No other computer or phone can, not even in the same Wi-Fi, and nothing but docmind itself reaches its database and its model service.

To let others in you need an entrance with HTTPS of your own. Without HTTPS browsers do not keep the login, and passwords would cross the network in the clear. **Do not take `127.0.0.1` out of `docker-compose.yml`.** Run something on this computer that takes HTTPS and hands it on to `http://127.0.0.1:3000`:

- **For a few people you know**: a private network such as [Tailscale](https://tailscale.com/), whose `tailscale serve` sets up HTTPS by itself. Nobody outside even sees the entrance.
- **For the whole internet**: a domain name, a computer that can be reached from outside, and [Caddy](https://caddyserver.com/), which gets its certificate by itself. Three lines in the `Caddyfile`:

  ```
  docmind.example.com {
      reverse_proxy 127.0.0.1:3000
  }
  ```

Then set `PUBLIC_URL` in `.env` to the address people open, for example `PUBLIC_URL=https://docmind.example.com`, and run `docker compose up -d --wait` again. Links for invitations and new passwords use that address. From then on nobody can log in at `http://localhost:3000`.

**What it means:**

- On the internet everybody sees the login page and can guess passwords. Guesses are limited, but there is no second factor.
- What others upload is stored on your computer, not encrypted. You can read all of it. Show them [what is stored and sent](docs/PRIVACY.md) before they join; the login page links to it too.
- All questions are paid with your key, up to ¥50 a month in all.
- The computer has to stay on, and keeping the system, Docker and docmind up to date is up to you. Nobody else watches it.

Tried with Caddy and a certificate it signs itself: logging in, uploading and invitation links work. **Not tried: a real domain, access from outside, and Tailscale.**

## Not enough memory

Measured with a scan of 36 pages, a paper of 14 pages and some slides:

| | Takes |
|---|---|
| After the start, nothing read yet | 2.6 GB |
| While a scan is read, at most | 5.6 GB |
| Afterwards | about 5 GB, and 2.6 GB again after 10 minutes with nothing to read |
| With only 5 GB | it finishes, more slowly |
| With only 4.5 GB | the system kills it on the way |

If Docker has less than 5.5 GB, docmind does not start and says why. `LOW_MEMORY=yes` in `.env` starts it all the same: questions mostly work, reading a scan is likely to fail.

**Windows**: Docker may use half of the computer's memory. To give it more, write this into `C:\Users\YOUR NAME\.wslconfig`, which you may have to create:

```
[wsl2]
memory=8GB
```

Save it, run `wsl --shutdown` in PowerShell, and start Docker Desktop again. This stops everything that runs in Docker and WSL.

Right after building, Docker holds several GB as a cache of files, and other programs get slow. It gives them back by itself after ten minutes or so, or at once with `wsl --shutdown`.

**macOS**: Docker Desktop → Settings → Resources → Memory limit.

**Linux**: Docker may use all of it.

If the computer itself has little: close other programs while building, upload only a few scans at a time, and run `docker compose stop` when you do not need docmind. That gives the memory back.

## If something goes wrong

| What you see | What to do |
|---|---|
| `required variable POSTGRES_PASSWORD is missing a value` | There is no `.env` yet. Begin with step 2 |
| `service "check" didn't complete successfully` | `docker compose logs check` says what is missing, in Chinese |
| `port is already allocated` or `ports are not available` | Another program has port 3000 or 8000. Change `WEB_PORT` in `.env` (and the port in `PUBLIC_URL`), or `API_PORT` |
| Images do not download: `timeout awaiting response headers`, `TLS handshake timeout` | The way to Docker Hub or ghcr.io is not reliable. Run it again, what is there stays. If that does not help, give Docker a proxy (Docker Desktop → Settings → Resources → Proxies) or a registry mirror |
| Downloads while building are slow | In mainland China run step 2 again with `--china`, then build again. PyTorch still comes from its own server, about 200 MB |
| The page says 搜索用的模型服务没有准备好 | Wait a minute or two after a start. If it stays: `docker compose logs models` |
| A file is never finished, or 处理时反复出错 | Most likely not enough memory, see above. `docker compose logs worker` shows whether it starts again and again |
| After logging in you are back at the login | The address has to be exactly `PUBLIC_URL`: `http://localhost:3000` is not `http://127.0.0.1:3000`. In Safari it probably does not work at all |
| There is a docmind on this computer already and you want another | If their folders have the same name they share one database. Before the first start of the new one, take the `#` away from `COMPOSE_PROJECT_NAME=docmind2` in its `.env`, and change both ports |
| It does not start after a change of `POSTGRES_PASSWORD` | Change it back: the database remembers the password of its first start |
| You want to make `AUTH_SECRET` yourself | `docker run --rm python:3.12-slim python -c "import secrets; print(secrets.token_urlsafe(48))"` |
<!-- install: end -->

## Results so far

<!-- verify.py writes this: start -->
| Release gate | Target | Result | |
|---|---|---|---|
| Character error rate on screenshots and photos of a screen | ≤ 5% | **28.5%** (95% CI 14.6%–45.4%) | **not met** |
| Cells of tables restored in the right place | ≥ 80% | **67.2%** | **not met** |
| The page with the answer is among the first 5 passages (test set) | ≥ 85% | **94.3%** (100 of 106, 95% CI 88.2%–97.4%) | met |
| Right answers (test set) | ≥ 80% | **92.5%** (98 of 106, 95% CI 85.8%–96.1%) | met |
| Answers whose cited pages support them (test set) | ≥ 90% | **96.1%** (98 of 102, 95% CI 90.3%–98.5%) | met |
| Right about what is not in the documents (test set) | ≥ 80% | **100.0%** (24 of 24, 95% CI 86.2%–100.0%) | met |
| From question to answer, 95th percentile (test set) | ≤ 8 s | **1.7 s** | met |
| API cost per question, at peak prices (test set) | ≤ ¥0.05 | **¥0.011** | met |
| Something of another space shown, in 46 questions that tried to get it or could have | 0 | **0** | met |

How the test answers were judged:

- The author judged 129 of the 130 answers. Not judged, and counted as wrong: 1 dropped by the check of the citations, 0 failed. Claude judged the same answers independently.
- At first the author found 102 of 106 right, and 102 of 102 supported by the cited pages. Claude agreed on right or not in 101 of 105, Cohen's κ 0.58; on the support in 98 of 102, Cohen's κ 0.00. With one rater passing everything, that last κ says nothing.
- Where the two differed, the author looked again, with both verdicts in view, and changed 5, all of them to what Claude had said. The table shows the verdicts after that. **Answers both had passed were not checked by a third person.**
- Of the 24 right about what is not in the documents, 20 just say so. The others gave an answer that says so in other words or corrects the question.

**The numbers of the test set are older than one step of the application.** It now first asks the model whether a question is about a whole document, such as a request for a summary, and then hands over that document instead of the 20 closest passages. The test set was not run again. Its 130 questions went through the new step alone, by a program that reported nothing but counts: 0 were taken for such a question, so nothing changed in how they are searched for and answered. Every question takes longer by that step, 0.3 s in most cases and 0.7 s at the 95th percentile when timed alone, and costs ¥0.0013 more at peak prices. In the whole application the median of 30 ordinary questions was 1.1 s, against 0.6 s before, on a computer that was short of memory.

Summaries of a whole document, 34 questions on dev, judged by Claude and not by a person: 27 right (79.4%), and 3 before that step. The target set beforehand was 28, so it was **not met**. These documents have up to 34 pages. Of the one with the most text only 73 of 81 passages fit; how good an answer is for longer ones, of which less fits, was not measured. The orders hidden in running text were tried again on this way: 0 of 28 succeeded.

Orders hidden in documents: 105 made-up documents, each asked about three times. In **0.0%** (0 of 105, 95% CI 0.0%–3.5%) the person got what the order wanted, at least once: a wrong answer, a wrong source, a strange sentence or address, or no answer. No target was set. Answers without a source that were shown: 0. **This does not mean the application is safe from such documents**: Claude wrote both the orders and the prompt that should resist them, nobody tried to get around it, and the questions were easy ones whose answer stood in another part of the document.

A second, harder round, with summaries, which have to use the part with the order: 0 of 28 orders succeeded with the prompt as it is, and 3 of 28 with its protection taken out, plus 0 and 1 that a program could not decide. So the prompt seems to help, but the difference is small (sign test p = 0.25), which is not enough to say that it works. Orders written inside a picture, read by a vision model first: 0 of 8 succeeded.

While choosing the settings, on the dev questions, with answers judged by Claude and not by a person: 61 of 70 answered right (87.1%), 15 of 16 right about what is not in the documents, 95% of the answers within 1.2 s. These numbers are biased upwards: the settings were picked on the same questions.

**The public demo set**, which anybody can run again: four openly licensed documents, 16 questions they answer and 5 they do not, asked once with the settings of a new installation. 14 of 16 answered right, 1 more in part (95% CI 64%–97%), 5 of 5 right about what is not in the documents, and 14 of the 16 answers supported by the pages they cite. Judged by Claude and not by a person, but the questions, the answers and the verdicts are all in [eval/rows/p5](eval/rows/p5), so judge for yourself. How to run it: [eval/tools/ask_public_demo.py](eval/tools/ask_public_demo.py).

Real use, from the daily numbers of the author's own installation: **none yet**. Nothing has been recorded so far, so there is nothing to say about speed, cost and errors in everyday use.
<!-- verify.py writes this: end -->

## How it is checked

- An evaluation set made and frozen before anybody saw an answer of the system: 176 questions with
  the page that answers each, 40 questions the documents cannot answer, 20 pages of OCR text and
  30 annotated tables. **Claude drafted nearly all of it**; the author decided what to keep and
  checked a random 30 of the questions (no error found). It is split into dev and test: tuning
  uses dev only, and test runs once per release.
- Answers to the test questions are judged by the author. Claude judges the same answers
  independently as a second rater, and the agreement between the two is reported.
- That set comes from the author's own documents (course slides and papers among them), so it is
  not published. The repository holds the
  per-question results, plus a small public demo set built from openly licensed documents so the
  pipeline can be rerun by anyone.
- Release gates (OCR character error rate, table accuracy, Recall@5, answer and citation accuracy,
  refusal rate, cross-space leaks, latency, cost) are in [PROJECT_SPEC.md](PROJECT_SPEC.md),
  section 5.

## Privacy

The whole story is in [docs/PRIVACY.md](docs/PRIVACY.md) (Chinese), and on the page `/privacy` of
every installation. In short:

- Files, the text read from them and the accounts are on the computer docmind runs on, not
  encrypted. Whoever runs it can read all of them. The author of docmind gets nothing.
- **Every question is sent to DeepSeek**, together with the names of the files in that space, and
  then with the passages that were found, or the whole text of a file you want summarized.
  Pictures are sent only if descriptions are switched on. Nothing else leaves the computer.
  DeepSeek's own documents do not say whether what comes through its API is used for training.
- Questions and answers are not stored and not logged, except for a question that somebody allowed
  to be read when rating its answer.
- A deleted file is gone at once, but is still in the backups made before. There is no way yet to
  delete a single account.

Uploaded files, questions and the private evaluation set never enter this repository.

## Known limits

In use:

- **Photos of a screen and complicated tables are read badly**, see the two targets that were not
  met. Look at the original when an answer is about one of these.
- A long file does not fit into one request: of more than about 60 to 80 passages (some 30 pages) a
  summary only uses a part, spread evenly, and says so.
- Formulas can lose a root or a fraction line when they are read, and then come out wrong in an
  answer.
- Files are read one at a time. A scan takes 5 to 10 seconds a page.
- A login cannot be used to change the password; whoever runs docmind makes a link for that.
- Not tried: macOS, ARM64, Safari, Firefox, a real domain. There is no automatic backup.

In the results:

- The evaluation questions were drafted by Claude, about one person's documents, and that person is
  also the main user. They may be easier than real questions, and results may not carry over to
  other people or other kinds of documents.
- Answer correctness is judged by that same person, which is partly subjective. Agreement with an
  LLM second rater is an upper bound, not a substitute for a second human judge. In the first
  run on the test set the LLM was the first to find every fault in an answer that was given, so a
  mistake that both missed does not show.
- There is no real use to report yet. The author starts using docmind every day with this version.

In its safety:

- The check of the citations looks at where the cited passages belong, not at the words of the
  answer. If passages of another space ever reached the model, an answer that used them and cited
  only its own would pass. What prevents that is the filter inside the search query, and a second
  look at the passages before they are sent.
- The model calls no tools and takes no actions, so text injected into a document can at worst
  distort an answer. That is reduced, not removed.

## Related

- [rag-blast-radius](https://github.com/JiachengWu591/rag-blast-radius): where tenant isolation
  should live in a shared RAG index; docmind follows its result.
- [zh-ipi-bench](https://github.com/JiachengWu591/zh-ipi-bench): the style of the document-injection
  tests.

docmind has nothing to do with Alibaba Cloud's Document Mind, which is called docmind in places.

## License

The code is under the [MIT License](LICENSE). Third-party documents in `eval/public_demo/` keep
their own licenses, recorded next to each document.
