// A real browser without a window, driven over its debugging port. Node has all that is needed
// for it, so this takes no dependency. Edge or Chrome has to be installed.
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

const PLACES = [
  process.env.BROWSER,
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
];

export class Browser {
  static async start() {
    const program = PLACES.find((path) => path && existsSync(path));
    if (!program) throw new Error("no Edge or Chrome found, set BROWSER to its path");
    const folder = await mkdtemp(join(tmpdir(), "docmind-e2e-"));
    const child = spawn(
      program,
      [
        "--headless=new",
        "--remote-debugging-port=0",
        `--user-data-dir=${folder}`,
        "--no-first-run",
        "--disable-extensions",
        "--disable-background-networking",
        "--lang=zh-CN",
        "about:blank",
      ],
      { stdio: "ignore" },
    );
    const file = join(folder, "DevToolsActivePort");
    for (let i = 0; i < 100 && !existsSync(file); i++) await sleep(100);
    const port = (await readFile(file, "utf8")).split("\n")[0];
    const [tab] = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).filter(
      (target) => target.type === "page",
    );
    const socket = new WebSocket(tab.webSocketDebuggerUrl);
    await new Promise((ready) => socket.addEventListener("open", ready, { once: true }));
    const browser = new Browser(socket, child, folder);
    for (const part of ["Page", "Runtime", "Network", "Log", "DOM"]) {
      await browser.send(`${part}.enable`);
    }
    return browser;
  }

  constructor(socket, child, folder) {
    Object.assign(this, { socket, child, folder, next: 1, waiting: new Map() });
    /** Every address that was asked for, what went wrong, and dialogs that were opened. */
    this.requests = [];
    this.complaints = [];
    this.dialogs = [];
    socket.addEventListener("message", ({ data }) => this.heard(JSON.parse(data)));
  }

  heard({ id, result, error, method, params }) {
    if (id) {
      const { resolve, reject } = this.waiting.get(id);
      this.waiting.delete(id);
      if (error) reject(new Error(error.message));
      else resolve(result);
    } else if (method === "Network.requestWillBeSent") {
      this.requests.push(params.request.url);
    } else if (method === "Runtime.exceptionThrown") {
      this.complaints.push(params.exceptionDetails.exception?.description ?? "exception");
    } else if (method === "Log.entryAdded" && params.entry.level === "error") {
      this.complaints.push(`${params.entry.text} ${params.entry.url ?? ""}`);
    } else if (method === "Page.javascriptDialogOpening") {
      this.dialogs.push(params.message);
      void this.send("Page.handleJavaScriptDialog", { accept: false });
    }
  }

  send(method, params = {}) {
    const id = this.next++;
    this.socket.send(JSON.stringify({ id, method, params }));
    return new Promise((resolve, reject) => this.waiting.set(id, { resolve, reject }));
  }

  async run(expression) {
    const { result, exceptionDetails } = await this.send("Runtime.evaluate", {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (exceptionDetails) throw new Error(exceptionDetails.exception?.description ?? "in the page");
    return result.value;
  }

  /** Waits until the expression is true in the page, and gives what it was. */
  async until(expression, seconds = 20) {
    const end = Date.now() + seconds * 1000;
    for (;;) {
      const value = await this.run(expression);
      if (value) return value;
      if (Date.now() > end) throw new Error(`waited ${seconds} s for: ${expression}`);
      await sleep(150);
    }
  }

  sees = (text, seconds) =>
    this.until(`document.body.innerText.includes(${JSON.stringify(text)})`, seconds);

  async open(address) {
    await this.send("Page.navigate", { url: address });
    await this.until("document.readyState === 'complete'");
  }

  async size(width, height, phone = false, dark = false) {
    await this.send("Emulation.setDeviceMetricsOverride", {
      width,
      height,
      deviceScaleFactor: phone ? 2 : 1,
      mobile: phone,
    });
    await this.send("Emulation.setTouchEmulationEnabled", { enabled: phone });
    await this.send("Emulation.setEmulatedMedia", {
      features: [{ name: "prefers-color-scheme", value: dark ? "dark" : "light" }],
    });
  }

  /** A real click in the middle of the n-th button, link or label with these words. */
  async click(words, n = 0) {
    const place = await this.until(`(() => {
      const all = [...document.querySelectorAll("button, a, label, summary")].filter((e) =>
        e.textContent.trim().startsWith(${JSON.stringify(words)}) && e.checkVisibility({visibilityProperty: true}));
      const element = all[${n}];
      if (!element || element.disabled) return null;
      element.scrollIntoView({ block: "center" });
      const box = element.getBoundingClientRect();
      return { x: box.x + Math.min(box.width / 2, 60), y: box.y + box.height / 2 };
    })()`);
    for (const type of ["mousePressed", "mouseReleased"]) {
      await this.send("Input.dispatchMouseEvent", { type, ...place, button: "left", clickCount: 1 });
    }
    await sleep(100);
  }

  async type(text) {
    await this.send("Input.insertText", { text });
  }

  async press(key, modifiers = 0) {
    const codes = { Enter: 13, Tab: 9, Escape: 27, " ": 32, PageDown: 34 };
    const text = key === "Enter" ? "\r" : key === " " ? " " : undefined;
    const event = { key, code: key === " " ? "Space" : key, windowsVirtualKeyCode: codes[key], modifiers };
    await this.send("Input.dispatchKeyEvent", { type: "keyDown", text, ...event });
    await this.send("Input.dispatchKeyEvent", { type: "keyUp", ...event });
    await sleep(60);
  }

  async choose(files) {
    const { result } = await this.send("Runtime.evaluate", {
      expression: "document.querySelector('input[type=file]')",
    });
    await this.send("DOM.setFileInputFiles", { files, objectId: result.objectId });
  }

  async picture(path) {
    await sleep(250);
    const { data } = await this.send("Page.captureScreenshot", { format: "png" });
    await writeFile(path, Buffer.from(data, "base64"));
  }

  async stop() {
    this.child.kill();
    await sleep(500);
    await rm(this.folder, { recursive: true, force: true, maxRetries: 5, retryDelay: 300 });
  }
}
