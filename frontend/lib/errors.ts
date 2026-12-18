/** What went wrong, in words for the person at the screen. */
import { moment } from "./text";

type Detail = Record<string, unknown>;

export class ApiError extends Error {
  constructor(
    /** 0: no answer at all. */
    readonly status: number,
    /** What the backend calls it, for example BUDGET_EXHAUSTED. */
    readonly code: string,
    /** What it says besides, for example when one may try again. */
    readonly detail: Detail = {},
  ) {
    super(`${status} ${code}`);
  }
}

const PASSWORD = "密码要 12 到 128 个字符，而且不能和邮箱一样。";

const MESSAGES: Record<string, string | ((detail: Detail) => string)> = {
  // Nothing there
  OFFLINE: "连不上 docmind。看看它是不是还开着，网络有没有断，然后再试一次。",
  BACKEND_UNAVAILABLE:
    "后台服务没有启动，或者正在启动。等一分钟再试；还不行，就在装 docmind 的电脑上运行 docker compose ps，看看哪个服务没起来。",
  SEARCH_UNAVAILABLE:
    "搜索用的模型服务没有准备好。刚启动时要等一两分钟；一直这样，就看看 models 这个服务有没有起来。",
  // Login
  LOGIN_BAD_CREDENTIALS: "邮箱或密码不对。",
  TOO_MANY_ATTEMPTS: ({ seconds }) =>
    `输错的次数太多了，请过 ${Math.ceil(Number(seconds) / 60) || 15} 分钟再试。`,
  SESSION_EXPIRED: "登录过期了，请重新登录。",
  ORIGIN_NOT_ALLOWED:
    "这个网址不在允许的名单里。请用设置里 PUBLIC_URL 写的网址打开，默认是 http://localhost:3000。",
  RESET_PASSWORD_BAD_TOKEN: "这个链接已经用过、过期了，或者不完整。请管理员重新生成一个。",
  RESET_PASSWORD_INVALID_PASSWORD: PASSWORD,
  REGISTER_INVALID_PASSWORD: PASSWORD,
  // Groups. The backend does not say why a link does not work, so this cannot either.
  INVITATION_NOT_VALID:
    "没有成功。可能是链接过期、作废或者用完了，也可能它只给有账号的人用。你以前注册过的话，请选“我有账号”。还不行，就请发链接的人重新发一个。",
  INVITATION_NOT_FOUND: "这个链接已经不在了。",
  OWNER_REQUIRED: "只有组长能做这件事。你可能已经不是组长了。",
  OWNER_CANNOT_LEAVE: "组长不能直接退出：先交给别人当组长，或者解散小组。",
  MEMBER_NOT_FOUND: "这个人已经不在小组里了。",
  PERSONAL_SPACE: "个人空间只有你自己能用，不能请别人进来。",
  // Spaces and documents
  SPACE_NOT_FOUND:
    "你已经不在刚才那个小组里了，或者它解散了。它的内容已经从这个页面上去掉。",
  DOCUMENT_NOT_FOUND: "这份文件已经删掉了。",
  NOT_YOUR_DOCUMENT: "这份文件是别人传的，只有传的人和组长能删。",
  ALREADY_UPLOADED: "这个空间里已经有同样的文件了。",
  FILE_TOO_LARGE: "文件太大了。",
  UNSUPPORTED_FILE:
    "不支持这种文件。能传的有 PDF、PPTX、PNG、JPG；Word 或旧版 PPT 请先另存为 PDF。",
  PDF_NOT_READY: "这份文件还没有转换好，等它处理完再打开。",
  // Questions
  ANSWERS_NOT_CONFIGURED:
    "还没有填 DeepSeek 的密钥，所以不能提问。管理员在 .env 里填好 DOCMIND_DEEPSEEK_API_KEY，再重新启动就行。",
  DAILY_LIMIT: ({ limit, again_at }) =>
    `今天的 ${Number(limit)} 次提问用完了，${again(String(again_at))}以后可以接着问。看文件、传文件不受影响。`,
  BUDGET_EXHAUSTED: "这个月调用大模型的额度用完了，下个月一号才能接着问。看文件、传文件不受影响。",
  NO_ANSWER: "大模型的服务没有给出回答，可能是它正忙。过一会儿再问一次。",
  ANSWER_REJECTED:
    "大模型给的回答没有通过出处检查，所以没有显示。没有可靠出处的回答一律不给你看；换个问法再试一次。",
};

/** The day begins in Beijing. Whoever is somewhere else also reads what time that is there. */
export function again(at: string, zone?: string): string {
  const beijing = moment(at, "Asia/Shanghai");
  const here = moment(at, zone);
  return `${beijing}（北京时间${here === beijing ? "" : `，你这里是 ${here}`}）`;
}

/** `otherwise` says what did not work, for example "没有删掉". */
export function explain(error: unknown, otherwise: string): string {
  if (!(error instanceof ApiError)) return `${otherwise}。刷新页面再试一次。`;
  const known = MESSAGES[error.code];
  if (known) return typeof known === "string" ? known : known(error.detail);
  if (error.status === 422) return `${otherwise}：填的内容不符合要求。`;
  if (error.status === 413) return "文件太大了。";
  return `${otherwise}（错误 ${error.status}）。再试一次，还不行就看看后台的日志。`;
}

/** Only a 401 means that the login no longer counts. A wrong password is a 400. */
export const isExpired = (error: unknown) => error instanceof ApiError && error.status === 401;

/** Not in this group any more, or there is no such group any more. */
export const isGone = (error: unknown) =>
  error instanceof ApiError && error.code === "SPACE_NOT_FOUND";

/** After this nothing of the space may stay on the page. */
export const isOver = (error: unknown) => isExpired(error) || isGone(error);

const FAILURES: Record<string, string> = {
  encrypted: "PDF 有密码，打不开。去掉密码再传",
  damaged: "文件坏了，打不开",
  conversion_failed: "PPTX 转换失败。先另存为 PDF 再传",
  too_many_pages: "页数太多",
  no_page_readable: "每一页都没读出来",
  timeout: "处理超时了",
  crashed: "处理时反复出错，可能是内存不够",
  internal: "处理时出错了，原因在后台的日志里",
};

export const explainFailure = (failure: string | null) =>
  FAILURES[failure ?? ""] ?? "没有处理成功";

const PROBLEMS: Record<string, string> = {
  parse_failed: "这一页没有读出来，问答里不会有它的内容",
  unreadable_symbols: "这一页有些符号认不出来",
  figure_not_described: "这一页有图片没有得到描述",
};

export const explainProblem = (problem: string) => PROBLEMS[problem] ?? "这一页可能不完整";
