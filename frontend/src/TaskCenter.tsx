import { useEffect, useRef, useState } from "react";
import {
  Bell,
  BellRing,
  CalendarClock,
  Check,
  ChevronRight,
  Clock,
  RefreshCw,
  X,
} from "lucide-react";
import { useAnimatedNumber } from "./motion";

type Api = <T>(path: string, body?: object) => Promise<T>;
export type TaskVenue = {
  stadium_id: string;
  venue_id: string;
  category_id: string;
  stadium_name: string;
  project_name: string;
  campus: string;
  paid: boolean;
};
type TaskResult = {
  message: string;
  round?: number;
  strategy?: "preferred" | "backup";
  rank?: number;
  official_confirmed?: boolean;
  slot?: { date: string; time: string; area: string };
};
type Task = {
  id: string;
  spec: {
    run_at: string;
    target_date: string;
    preferred: string[];
    backup: string[];
    monitor?: { start_at: string | null; interval_minutes: number; rounds: number } | null;
  };
  scope: Omit<TaskVenue, "paid">;
  state: string;
  next_at?: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  result: TaskResult | null;
};
type DailyPlan = Pick<Task, "id" | "spec" | "scope">;
type Notice = {
  id: number;
  task_id: string;
  created_at: string;
  state: string;
  title: string;
  message: string;
  read: boolean;
};
export type Inbox = { unread: number; records: Notice[] };
const emptyInbox: Inbox = { unread: 0, records: [] };
const states: Record<string, string> = {
  queued: "待执行",
  running: "执行中",
  success: "预约成功",
  unconfirmed: "待官方核对",
  unknown: "结果未知",
  failed: "失败",
  no_match: "无匹配时段",
  cancelled: "已取消任务",
  missed: "已错过执行",
};
const nativeDesktop = navigator.userAgent.includes("Electron/");
const desktopKey = "sportmate_desktop_notifications";

function chineseTime(value: string) {
  return new Date(value).toLocaleString("zh-CN", {
    timeZone: "Asia/Shanghai",
    hour12: false,
  });
}
function beijingNow(offsetMinutes = 0) {
  return new Date(Date.now() + (8 * 60 + offsetMinutes) * 60000)
    .toISOString()
    .slice(0, 16);
}
function beijingDate(offsetDays = 0) {
  return new Date(Date.now() + (8 * 60 + offsetDays * 24 * 60) * 60000)
    .toISOString()
    .slice(0, 10);
}
function supportsDesktop() {
  return !nativeDesktop && typeof Notification !== "undefined";
}

export function useInbox(api: Api) {
  const [inbox, setInbox] = useState<Inbox>(emptyInbox);
  const [desktop, setDesktop] = useState(
    () =>
      supportsDesktop() &&
      localStorage.getItem(desktopKey) === "1" &&
      Notification.permission === "granted",
  );
  const [permissionMessage, setPermissionMessage] = useState("");
  const latest = useRef<number | null>(null);
  const enabled = useRef(desktop);
  useEffect(() => {
    enabled.current = desktop;
  }, [desktop]);
  async function refresh() {
    const next = await api<Inbox>("notifications");
    const last = latest.current;
    if (
      last !== null &&
      enabled.current &&
      supportsDesktop() &&
      Notification.permission === "granted"
    ) {
      for (const note of next.records.filter((r) => r.id > last).reverse()) {
        try {
          new Notification(note.title, {
            body: note.message,
            tag: `sportmate-${note.id}`,
          });
        } catch {
          /* The persisted inbox remains available. */
        }
      }
    }
    latest.current = Math.max(last ?? 0, ...next.records.map((r) => r.id), 0);
    setInbox(next);
  }
  useEffect(() => {
    let active = true;
    let inFlight = false;
    const update = async () => {
      if (!active || inFlight) return;
      inFlight = true;
      try {
        await refresh();
      } catch {
        /* Retry on next local poll. */
      } finally {
        inFlight = false;
      }
    };
    void update();
    const timer = setInterval(update, 2500);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, []);
  async function markRead() {
    setInbox(await api<Inbox>("notifications/read", {}));
  }
  async function toggleDesktop() {
    if (desktop) {
      localStorage.removeItem(desktopKey);
      setDesktop(false);
      setPermissionMessage("已关闭浏览器通知。站内记录仍会保存。");
      return;
    }
    if (!supportsDesktop()) {
      setPermissionMessage("当前浏览器不支持系统通知，站内记录仍可用。");
      return;
    }
    const permission = await Notification.requestPermission();
    if (permission === "granted") {
      localStorage.setItem(desktopKey, "1");
      setDesktop(true);
      setPermissionMessage("已启用本机浏览器通知。");
    } else setPermissionMessage("未获得浏览器通知权限，站内记录仍可用。");
  }
  return {
    inbox,
    desktop,
    permissionMessage,
    refresh,
    markRead,
    toggleDesktop,
  };
}

export default function TaskCenter({
  api,
  venue,
  times,
  connected,
  onChoose,
  inbox,
  desktop,
  permissionMessage,
  onDesktop,
  onRead,
  onRefreshInbox,
  onOrders,
}: {
  api: Api;
  venue: TaskVenue | null;
  times: string[];
  connected: boolean;
  onChoose: () => void;
  inbox: Inbox;
  desktop: boolean;
  permissionMessage: string;
  onDesktop: () => Promise<void>;
  onRead: () => Promise<void>;
  onRefreshInbox: () => Promise<void>;
  onOrders: () => void;
}) {
  const [tasks, setTasks] = useState<Task[]>([]),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [message, setMessage] = useState("");
  const [monitoringSupported, setMonitoringSupported] = useState(false);
  const [plans, setPlans] = useState<DailyPlan[]>([]);
  const [daily, setDaily] = useState(true);
  const [monitor, setMonitor] = useState(true);
  const [dailyTime, setDailyTime] = useState("07:02");
  const [entryOffset, setEntryOffset] = useState("0");
  const [monitorStart, setMonitorStart] = useState("");
  const [interval, setIntervalMinutes] = useState("3");
  const [rounds, setRounds] = useState("10");
  const dailyEnabled = monitoringSupported && daily;
  const monitorEnabled = monitoringSupported && (daily || monitor);
  const [runAt, setRunAt] = useState(() => beijingNow(2)),
    [targetDate, setTargetDate] = useState(() => beijingDate(1));
  const [preferred, setPreferred] = useState(""),
    [backup, setBackup] = useState(""),
    [hint, setHint] = useState(""),
    [confirmed, setConfirmed] = useState(false);
  const [cancelTarget, setCancelTarget] = useState<Task | null>(null);
  const loading = useRef(false);
  const queuedCount = useAnimatedNumber(
    tasks.filter((t) => t.state === "queued").length,
  );
  const successCount = useAnimatedNumber(
    tasks.filter((t) => t.state === "success").length,
  );
  const unreadCount = useAnimatedNumber(inbox.unread);
  const [power, setPower] = useState<{supported: boolean; active: boolean; error: boolean} | null>(null);

  async function refresh() {
    const data = await api<{
      records: Task[];
      plans?: DailyPlan[];
      monitoring_supported?: boolean;
      power?: { supported: boolean; active: boolean; error: boolean };
    }>("tasks");
    setTasks(data.records);
    setPlans(data.plans ?? []);
    setMonitoringSupported(data.monitoring_supported === true);
    setPower(data.power ?? null);
  }
  useEffect(() => {
    let active = true;
    let pending = false;
    const update = async () => {
      if (!active || pending) return;
      pending = true;
      try {
        await refresh();
      } catch (cause) {
        if (active) setError((cause as Error).message);
      } finally {
        pending = false;
      }
    };
    void update();
    const timer = setInterval(update, 1800);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, []);
  async function run(action: () => Promise<void>) {
    if (loading.current) return;
    loading.current = true;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      loading.current = false;
      setBusy(false);
    }
  }
  function appendTime(tier: "preferred" | "backup") {
    if (!hint) return;
    const existing = (preferred + "\n" + backup)
      .split("\n")
      .map((value) => value.trim());
    if (existing.includes(hint)) return;
    const setter = tier === "preferred" ? setPreferred : setBackup;
    setter((value) => [value.trim(), hint].filter(Boolean).join("\n"));
  }
  async function create() {
    if (!venue || !confirmed) return;
    await run(async () => {
      const now = beijingNow();
      const nextDay = `${beijingDate()}T${dailyTime}` <= now ? 1 : 0;
      const result = await api<Task | DailyPlan>("tasks/create", {
        stadium_id: venue.stadium_id,
        venue_id: venue.venue_id,
        category_id: venue.category_id,
        run_at: `${dailyEnabled ? `${beijingDate(nextDay)}T${dailyTime}` : runAt}:00+08:00`,
        target_date: dailyEnabled ? beijingDate(nextDay + Number(entryOffset)) : targetDate,
        ...(monitorEnabled ? {
          daily: dailyEnabled,
          monitor: {
            start_at: monitorStart ? `${monitorStart}:00` : null,
            interval_minutes: Number(interval),
            rounds: Number(rounds),
          },
        } : {}),
        preferred: preferred
          .split("\n")
          .map((s) => s.trim())
          .filter(Boolean),
        backup: backup
          .split("\n")
          .map((s) => s.trim())
          .filter(Boolean),
        confirmed: true,
      });
      setMessage(
        `${dailyEnabled ? "每日计划已启用，首次" : "任务已保存，计划"}在 ${chineseTime(result.spec.run_at)} 执行。`,
      );
      setConfirmed(false);
      await refresh();
    });
  }
  async function cancel() {
    if (!cancelTarget) return;
    const task = cancelTarget;
    setCancelTarget(null);
    await run(async () => {
      await api<Task>(`tasks/${task.id}/cancel`, {});
      setMessage("已取消待执行任务。");
      await refresh();
      await onRefreshInbox();
    });
  }

  return (
    <div className="tasks-workspace">
      <div className="task-metrics">
        <div className="metric">
          <div className="metric-head">
            待执行任务 <Clock size={18} />
          </div>
          <strong>{queuedCount ?? 0}</strong>
          <small>北京时间调度</small>
          {power?.supported && (
            <small role="status">{power.error ? "防休眠启用异常" : power.active ? "防休眠已启用 · 可熄屏" : "暂无任务 · 防休眠关闭"}</small>
          )}
        </div>
        <div className="metric">
          <div className="metric-head">
            已核对成功 <Check size={18} />
          </div>
          <strong>{successCount ?? 0}</strong>
          <small>学校订单已确认</small>
        </div>
        <div className="metric">
          <div className="metric-head">
            未读通知 <Bell size={18} />
          </div>
          <strong>{unreadCount ?? 0}</strong>
          <small>本地通知中心</small>
        </div>
      </div>
      {error && (
        <div className="message error" role="alert">
          {error}
        </div>
      )}
      {message && (
        <div className="message notice" role="status">
          {message}
        </div>
      )}
      <div className="task-layout">
        <section className="panel task-form">
          <div className="section-heading">
            <div>
              <h2>创建定时任务</h2>
              <p>按填写顺序检查首选和备选，约到一笔即结束当次任务。</p>
            </div>
            <CalendarClock size={21} />
          </div>
          {venue ? (
            <div className="task-scope">
              <strong>{venue.stadium_name}</strong>
              <span>
                {venue.campus} · {venue.project_name}
                {venue.paid ? " · 收费项目" : ""}
              </span>
              <button className="text-button" onClick={onChoose}>
                更换项目 <ChevronRight size={15} />
              </button>
            </div>
          ) : (
            <div className="task-scope">
              <span>请先在场馆预约页选择一个运动项目。</span>
              <button onClick={onChoose}>选择场馆项目</button>
            </div>
          )}
          {monitoringSupported && (
            <label>
              运行方式
              <select aria-label="运行方式" value={daily ? "daily" : "once"} onChange={(e) => {
                setDaily(e.target.value === "daily");
                setConfirmed(false);
              }}>
                <option value="daily">每日自动预约</option>
                <option value="once">仅执行一次</option>
              </select>
            </label>
          )}
          {dailyEnabled ? (
            <div className="task-fields">
              <label>
                每日开始时间（北京时间）
                <input type="time" value={dailyTime} onChange={(e) => setDailyTime(e.target.value)} />
              </label>
              <label>
                预约入场日期
                <select value={entryOffset} onChange={(e) => setEntryOffset(e.target.value)}>
                  <option value="0">执行当天</option>
                  <option value="1">执行日的次日</option>
                </select>
              </label>
            </div>
          ) : <div className="task-fields">
            <label>
              任务执行时间（北京时间）
              <input
                type="datetime-local"
                aria-label="任务执行时间"
                value={runAt}
                onChange={(e) => setRunAt(e.target.value)}
              />
            </label>
            <label>
              预约入场日期
              <input
                type="date"
                aria-label="预约入场日期"
                value={targetDate}
                onChange={(e) => setTargetDate(e.target.value)}
              />
            </label>
          </div>}
          {monitoringSupported && !dailyEnabled && (
            <label className="checkbox task-confirm">
              <input type="checkbox" checked={monitor} onChange={(e) => setMonitor(e.target.checked)} />
              首次未约到后继续捡漏
            </label>
          )}
          {monitorEnabled && (
            <div className="task-fields">
              <label>
                捡漏开始时间（北京时间，选填）
                <input type="time" value={monitorStart} onChange={(e) => setMonitorStart(e.target.value)} />
                <small className="muted">留空时，首次预约后间隔一轮开始。</small>
              </label>
              <label>
                每轮间隔（分钟）
                <input type="number" min="1" max="60" value={interval} onChange={(e) => setIntervalMinutes(e.target.value)} />
              </label>
              <label>
                捡漏轮数
                <input type="number" min="1" max="60" value={rounds} onChange={(e) => setRounds(e.target.value)} />
              </label>
            </div>
          )}
          {times.length > 0 && (
            <div className="task-hints">
              <label>
                官方时段参考
                <select
                  value={hint}
                  onChange={(e) => setHint(e.target.value)}
                  aria-label="官方时段参考"
                >
                  <option value="">选择时段</option>
                  {times.map((t) => (
                    <option key={t}>{t}</option>
                  ))}
                </select>
              </label>
              <div className="actions">
                <button
                  disabled={!hint}
                  onClick={() => appendTime("preferred")}
                >
                  加入首选
                </button>
                <button disabled={!hint} onClick={() => appendTime("backup")}>
                  加入备选
                </button>
              </div>
            </div>
          )}
          <label>
            首选时段（优先从上到下）
            <textarea
              aria-label="首选时段"
              rows={3}
              placeholder="19:30-21:00"
              value={preferred}
              onChange={(e) => setPreferred(e.target.value)}
            />
          </label>
          <label>
            备选时段（首选无余量时考虑）
            <textarea
              aria-label="备选时段"
              rows={3}
              placeholder="18:00-19:30"
              value={backup}
              onChange={(e) => setBackup(e.target.value)}
            />
          </label>
          <small className="muted">
            每行一个 HH:MM-HH:MM
            时段，执行时按官方可用的免费场地选择一片或一个名额。
          </small>
          <label className="checkbox task-confirm">
            <input
              type="checkbox"
              aria-label="确认定时预约授权"
              checked={confirmed}
              onChange={(e) => setConfirmed(e.target.checked)}
            />
            {dailyEnabled ? "授权每天自动预约，单日最多预约一笔免费场次" : "确认授权任务到点执行单次免费预约"}
          </label>
          <div className="actions">
            <button
              className="primary"
              disabled={
                busy ||
                !connected ||
                !venue ||
                venue.paid ||
                !preferred.trim() ||
                (dailyEnabled ? !dailyTime : !runAt || !targetDate) ||
                (monitorEnabled && (
                  !Number.isInteger(Number(interval)) || Number(interval) < 1 || Number(interval) > 60 ||
                  !Number.isInteger(Number(rounds)) || Number(rounds) < 1 || Number(rounds) > 60
                )) ||
                !confirmed
              }
              onClick={create}
            >
              保存并启用任务
            </button>
          </div>
          <p className="muted">
            任务依赖本机服务持续运行；预约结果待核对时将停止，便于你查看官方订单。
          </p>
        </section>
        <section className="panel task-list">
          <div className="section-heading">
            <div>
              <h2>预约任务</h2>
              <p>任务执行状态与策略命中记录</p>
            </div>
            <button
              className="icon-button"
              aria-label="刷新任务"
              disabled={busy}
              onClick={() => run(refresh)}
            >
              <RefreshCw size={17} />
            </button>
          </div>
          {plans.map((plan) => (
            <article className="task-card" key={plan.id}>
              <div className="task-card-heading">
                <div>
                  <strong>{plan.scope.stadium_name}</strong>
                  <small>{plan.scope.project_name} · {plan.scope.campus}</small>
                </div>
                <span className="state-badge">每日计划</span>
              </div>
              <p>下次启动 {chineseTime(plan.spec.run_at)} · 入场 {plan.spec.target_date}</p>
              <p>首选 {plan.spec.preferred.join("、")} · 备选 {plan.spec.backup.join("、") || "未设置"}</p>
              {plan.spec.monitor && (
                <small>
                  {plan.spec.monitor.start_at ? `捡漏 ${plan.spec.monitor.start_at.slice(0, 5)} 开始 · ` : ""}
                  每 {plan.spec.monitor.interval_minutes} 分钟一次 · {plan.spec.monitor.rounds} 轮
                </small>
              )}
              <div className="actions">
                <button className="small" disabled={busy} onClick={() => run(async () => {
                  await api(`tasks/plans/${plan.id}/cancel`, {});
                  setMessage("已停止每日计划。");
                  await refresh();
                  await onRefreshInbox();
                })}>
                  停止每日计划
                </button>
              </div>
            </article>
          ))}
          {!tasks.length && !plans.length && (
            <div className="empty">
              <CalendarClock size={32} />
              <strong>暂无预约任务</strong>
              <span>选择项目并保存定时任务后，会在此显示。</span>
            </div>
          )}
          {tasks.map((task) => (
            <article className="task-card" key={task.id}>
              <div className="task-card-heading">
                <div>
                  <strong>{task.scope.stadium_name}</strong>
                  <small>
                    {task.scope.project_name} · {task.scope.campus}
                  </small>
                </div>
                <span
                  className={`state-badge ${task.state === "success" ? "positive" : ""}`}
                >
                  <span className="dot" />
                  {task.state === "queued" && task.result?.round ? "等待捡漏" : states[task.state] || task.state}
                </span>
              </div>
              <dl className="task-dates">
                <div>
                  <dt>计划执行</dt>
                  <dd>{chineseTime(task.spec.run_at)}</dd>
                </div>
                <div>
                  <dt>入场日期</dt>
                  <dd>{task.spec.target_date}</dd>
                </div>
              </dl>
              <div className="task-times">
                <span>首选</span>
                {task.spec.preferred.map((t) => (
                  <b key={t}>{t}</b>
                ))}
              </div>
              <div className="task-times">
                <span>备选</span>
                {task.spec.backup.length ? (
                  task.spec.backup.map((t) => <b key={t}>{t}</b>)
                ) : (
                  <small>未设置</small>
                )}
              </div>
              {task.result && (
                <div className="task-result">
                  <strong>
                    {task.result.strategy
                      ? `${task.result.strategy === "preferred" ? "首选" : "备选"} ${task.result.rank} 命中`
                      : task.state === "queued" && task.result.round ? `第 ${task.result.round} 轮 · ${task.next_at ? chineseTime(task.next_at) : ""}` : states[task.state]}
                  </strong>
                  <span>{task.result.message}</span>
                  {task.result.slot && (
                    <span>
                      {task.result.slot.date} {task.result.slot.time} ·{" "}
                      {task.result.slot.area}
                    </span>
                  )}
                  {task.state === "success" ||
                  task.state === "unconfirmed" ||
                  task.state === "unknown" ? (
                    <button className="text-button" onClick={onOrders}>
                      查看我的预约 <ChevronRight size={15} />
                    </button>
                  ) : null}
                </div>
              )}
              {task.started_at && (
                <small className="muted">
                  开始于 {chineseTime(task.started_at)}
                  {task.finished_at
                    ? ` · 结束于 ${chineseTime(task.finished_at)}`
                    : ""}
                </small>
              )}
              {task.state === "queued" && (
                <button
                  className="small"
                  disabled={busy}
                  onClick={() => setCancelTarget(task)}
                >
                  取消任务
                </button>
              )}
            </article>
          ))}
        </section>
      </div>
      <section className="panel notices">
        <div className="section-heading">
          <div>
            <h2>预约结果通知</h2>
            <p>{nativeDesktop ? "关闭窗口后后台继续运行，可在系统托盘或菜单栏管理系统通知。" : "任务结束后保存通知，关闭网页后也可再次查看。"}</p>
          </div>
          <div className="actions">
            <button onClick={onDesktop}>
              <BellRing size={16} />
              {desktop ? "关闭浏览器通知" : "启用浏览器通知"}
            </button>
            <button disabled={!inbox.unread} onClick={() => run(onRead)}>
              全部已读
            </button>
          </div>
        </div>
        {permissionMessage && (
          <p className="muted" role="status">
            {permissionMessage}
          </p>
        )}
        {!inbox.records.length && (
          <div className="empty">
            <Bell size={28} />
            <strong>暂无通知</strong>
            <span>成功、失败、取消及待核对结果均会记录。</span>
          </div>
        )}
        {inbox.records.map((note) => (
          <article
            className={`notice-row ${note.read ? "" : "unread"}`}
            key={note.id}
          >
            <span className="notification-icon">
              <Bell size={17} />
            </span>
            <div>
              <strong>
                {note.title}
                {!note.read && <span className="unread-dot" />}
              </strong>
              <p>{note.message}</p>
              <small>{chineseTime(note.created_at)}</small>
            </div>
          </article>
        ))}
      </section>
      {cancelTarget && (
        <div className="overlay">
          <section
            className="dialog"
            role="dialog"
            aria-modal="true"
            aria-label="取消待执行任务"
          >
            <div className="section-heading">
              <h2>取消待执行任务</h2>
              <button
                className="icon-button"
                aria-label="关闭"
                onClick={() => setCancelTarget(null)}
              >
                <X size={18} />
              </button>
            </div>
            <p>确认取消 {cancelTarget.scope.project_name} 的预约计划？</p>
            <div className="dialog-actions">
              <button onClick={() => setCancelTarget(null)}>返回</button>
              <button className="danger" onClick={cancel}>
                确认取消任务
              </button>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
