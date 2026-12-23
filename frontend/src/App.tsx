import { useEffect, useRef, useState } from "react";
import {
  Activity,
  ArrowLeft,
  Bell,
  CalendarClock,
  CalendarDays,
  Check,
  ChevronLeft,
  ChevronRight,
  CircleHelp,
  Clock,
  Dumbbell,
  Heart,
  LayoutGrid,
  LogOut,
  MapPin,
  Moon,
  RefreshCw,
  Search,
  Settings2,
  ShieldCheck,
  Sun,
  Ticket,
  X,
} from "lucide-react";
import TaskCenter, { useInbox } from "./TaskCenter";
import {
  useAnimatedNumber,
  useSlidingNavIndicator,
  useSpotlightAndTilt,
} from "./motion";

const PAGE_ORDER: Page[] = ["venues", "tasks", "orders", "settings"];

function KpiNumber({ value }: { value: number | null }) {
  const animated = useAnimatedNumber(value);
  return <>{animated === null ? "—" : animated}</>;
}

type Session = {
  status: string;
  message: string;
  qr_ready: boolean;
  saved_session: boolean;
  saved_password?: boolean;
  password_captcha_ready?: boolean;
  generation?: number;
  checked_at?: string;
};
type Category = { category_id: string; name: string };
type Stadium = {
  stadium_id: string;
  name: string;
  location: string;
  campus: string;
};
type Venue = {
  stadium_id: string;
  venue_id: string;
  category_id: string;
  stadium_name: string;
  project_name: string;
  campus: string;
  paid: boolean;
};
type Slot = {
  slot_token: string;
  date: string;
  time: string;
  area: string;
  remaining: number;
  total: number;
  booked: number;
  status: string;
  price: number | null;
};
type SlotResult = {
  slots: Slot[];
  fetched_at: string;
  can_choose: boolean | null;
  minimum_people: number;
};
type Challenge = {
  challenge: string;
  image: string;
  suggestion: string;
  expires_in: number;
  slot: {
    stadium: string;
    project: string;
    date: string;
    time: string;
    area: string;
    price: number;
  };
};
type Order = {
  token: string;
  date: string;
  time: string;
  venue: string;
  state: string;
};
type Detail = {
  date: string;
  time: string;
  area: string;
  state: string;
  price: string;
  cancel_token: string | null;
};
type OrderDetails = { state: string; venue: string; details: Detail[] };
type Preferences = {
  theme: "light" | "dark" | "system";
  default_campus: string;
  default_category: string;
  date_filter: "all" | "today" | "tomorrow";
  available_only: boolean;
  auto_restore: boolean;
};
type Favorite = Omit<Venue, "paid">;
type Config = {
  schema_version: 1;
  preferences: Preferences;
  favorites: Favorite[];
};
type Page = "venues" | "tasks" | "orders" | "settings";

const DEFAULT: Config = {
  schema_version: 1,
  preferences: {
    theme: "dark",
    default_campus: "",
    default_category: "",
    date_filter: "all",
    available_only: false,
    auto_restore: true,
  },
  favorites: [],
};
const labels: Record<string, string> = {
  active: "有效预约",
  cancelled: "已取消",
  ended: "已核销",
  unverified: "未核销",
  unknown: "待核对",
};
const PAGE_SIZE = 20;

async function api<T>(path: string, body?: object): Promise<T> {
  const response = await fetch(`/api/${path}`, {
    method: body ? "POST" : "GET",
    headers: {
      "X-SportMate": "local",
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(
      typeof payload.detail === "string"
        ? payload.detail
        : "操作未完成，请检查输入或学校服务状态。",
    );
  }
  return response.json();
}

function dayString(offset: number) {
  const date = new Date();
  date.setDate(date.getDate() + offset);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}
function dateLabel(date: string) {
  return date === dayString(0)
    ? `今天 ${date.slice(5)}`
    : date === dayString(1)
      ? `明天 ${date.slice(5)}`
      : date;
}
function StateBadge({ state }: { state: string }) {
  return (
    <span
      className={`state-badge ${state === "active" || state === "available" ? "positive" : ""}`}
    >
      <span className="dot" />
      {labels[state] ||
        ({ available: "有余量", full: "已满", unavailable: "不可选" }[state] ??
          "待核对")}
    </span>
  );
}
function Empty({
  icon: Icon = CalendarDays,
  title,
  description,
}: {
  icon?: typeof CalendarDays;
  title: string;
  description: string;
}) {
  return (
    <div className="empty">
      <Icon size={32} strokeWidth={1.5} />
      <strong>{title}</strong>
      <span>{description}</span>
    </div>
  );
}
function Modal({
  title,
  children,
  onClose,
}: {
  title: string;
  children: React.ReactNode;
  onClose: () => void;
}) {
  return (
    <div className="overlay" role="presentation">
      <section
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-label={title}
      >
        <div className="section-heading">
          <h2>{title}</h2>
          <button className="icon-button" aria-label="关闭" onClick={onClose}>
            <X size={18} />
          </button>
        </div>
        {children}
      </section>
    </div>
  );
}

export default function App() {
  const [page, setPage] = useState<Page>("venues");
  const [wipeDir, setWipeDir] = useState<"wipe-fwd" | "wipe-back">("wipe-fwd");
  const navRef = useRef<HTMLElement | null>(null);
  const navSlide = useSlidingNavIndicator(navRef, page);
  useSpotlightAndTilt();
  const taskInbox = useInbox(api);
  const [session, setSession] = useState<Session>({
    status: "signed_out",
    message: "正在连接本地服务…",
    qr_ready: false,
    saved_session: false,
  });
  const [config, setConfig] = useState<Config>(DEFAULT),
    [draft, setDraft] = useState<Preferences>(DEFAULT.preferences),
    [configReady, setConfigReady] = useState(false);
  const [categories, setCategories] = useState<Category[]>([]),
    [allStadiums, setAllStadiums] = useState<Stadium[]>([]),
    [stadiums, setStadiums] = useState<Stadium[]>([]),
    [venues, setVenues] = useState<Venue[]>([]);
  const [campus, setCampus] = useState(""),
    [category, setCategory] = useState(""),
    [stadium, setStadium] = useState<Stadium | null>(null),
    [venue, setVenue] = useState<Venue | null>(null),
    [search, setSearch] = useState("");
  const [inventory, setInventory] = useState<SlotResult | null>(null),
    [date, setDate] = useState(""),
    [available, setAvailable] = useState(false),
    [slotPage, setSlotPage] = useState(1);
  const [busy, setBusy] = useState(""),
    [error, setError] = useState(""),
    [notice, setNotice] = useState(""),
    [qrVersion, setQrVersion] = useState(0);
  const [challenge, setChallenge] = useState<Challenge | null>(null),
    [code, setCode] = useState("");
  const [orders, setOrders] = useState<Order[]>([]),
    [orderPage, setOrderPage] = useState(1),
    [orderMore, setOrderMore] = useState(false);
  const [selectedOrder, setSelectedOrder] = useState<Order | null>(null),
    [details, setDetails] = useState<OrderDetails | null>(null),
    [cancelDetail, setCancelDetail] = useState<Detail | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);
  const loading = useRef(false);
  const [loginAccount, setLoginAccount] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [rememberPassword, setRememberPassword] = useState(false);
  const [loginCaptcha, setLoginCaptcha] = useState("");
  const connected = session.status === "connected";
  const authenticating = [
    "initializing",
    "waiting",
    "scanned",
    "verifying",
    "password_challenge",
  ].includes(session.status);

  async function run(label: string, action: () => Promise<void>) {
    if (loading.current) return;
    loading.current = true;
    setBusy(label);
    setError("");
    try {
      await action();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      loading.current = false;
      setBusy("");
    }
  }

  const applyConfig = (next: Config) => {
    setConfig(next);
    setDraft(next.preferences);
  };

  useEffect(() => {
    let active = true;
    api<Config>("config")
      .then((next) => {
        if (active) {
          applyConfig(next);
          setConfigReady(true);
        }
      })
      .catch((cause) => {
        if (active) {
          setError((cause as Error).message);
          setConfigReady(true);
        }
      });
    const update = () =>
      api<Session>("state")
        .then((next) => {
          if (active) setSession(next);
        })
        .catch(() => {
          if (active)
            setSession((previous) => ({
              ...previous,
              status: "offline",
              message: "本地服务连接失败，请重新启动。",
            }));
        });
    update();
    const timer = setInterval(update, 1400);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    const media = matchMedia("(prefers-color-scheme: dark)");
    const update = () => {
      document.documentElement.dataset.theme =
        config.preferences.theme === "system"
          ? media.matches
            ? "dark"
            : "light"
          : config.preferences.theme;
    };
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, [config.preferences.theme]);

  useEffect(() => {
    if (!configReady) return;
    if (connected) {
      void run("加载场馆目录", () => loadDirectory(config.preferences));
    } else if (!authenticating) {
      clearVenue();
      setStadiums([]);
      setAllStadiums([]);
      setCategories([]);
      setOrders([]);
      setDetails(null);
      setSelectedOrder(null);
      setChallenge(null);
    }
  }, [connected, configReady, session.status, session.saved_session, session.generation]);

  function clearVenue() {
    setStadium(null);
    setVenue(null);
    setVenues([]);
    setInventory(null);
    setDate("");
    setSlotPage(1);
  }

  async function loadDirectory(preferences: Preferences = config.preferences) {
    const catalog = await api<{ categories: Category[]; stadiums: Stadium[] }>(
      "catalog",
    );
    setCategories(catalog.categories);
    setAllStadiums(catalog.stadiums);
    const chosenCategory = catalog.categories.some(
      (c) => c.category_id === preferences.default_category,
    )
      ? preferences.default_category
      : "";
    setCategory(chosenCategory);
    setCampus(
      catalog.stadiums.some((s) => s.campus === preferences.default_campus)
        ? preferences.default_campus
        : "",
    );
    setAvailable(preferences.available_only);
    setSearch("");
    clearVenue();
    setStadiums(
      chosenCategory
        ? await api<Stadium[]>(`stadiums/${chosenCategory}`)
        : catalog.stadiums,
    );
  }

  async function changeCategory(value: string) {
    await run("筛选运动项目", async () => {
      setCategory(value);
      clearVenue();
      setStadiums(
        value ? await api<Stadium[]>(`stadiums/${value}`) : allStadiums,
      );
    });
  }
  function changeCampus(value: string) {
    setCampus(value);
    clearVenue();
  }

  async function selectStadium(value: Stadium) {
    await run("加载场馆项目", async () => {
      setStadium(value);
      setVenue(null);
      setInventory(null);
      setVenues([]);
      setSlotPage(1);
      const next = await api<Venue[]>(`venues/${value.stadium_id}`);
      setVenues(next);
      const filtered = next.filter(
        (v) => !category || v.category_id === category,
      );
      if (filtered.length === 1) await loadSlots(filtered[0]);
    });
  }

  async function loadSlots(value: Venue) {
    setVenue(value);
    setInventory(null);
    setDate("");
    setSlotPage(1);
    const next = await api<SlotResult>(
      `slots/${value.stadium_id}/${value.venue_id}`,
    );
    setInventory(next);
    const filter = config.preferences.date_filter;
    if (filter !== "all") {
      const day = dayString(filter === "today" ? 0 : 1);
      if (next.slots.some((s) => s.date === day)) setDate(day);
    }
  }

  async function openFavorite(favorite: Favorite) {
    setPage("venues");
    setSearch("");
    await run("打开收藏项目", async () => {
      const catalog = await api<{
        categories: Category[];
        stadiums: Stadium[];
      }>("catalog");
      setAllStadiums(catalog.stadiums);
      setCategories(catalog.categories);
      setStadiums(catalog.stadiums);
      setCampus(favorite.campus);
      setCategory("");
      const target = catalog.stadiums.find(
        (s) => s.stadium_id === favorite.stadium_id,
      );
      clearVenue();
      if (!target) throw new Error("该收藏场馆已不在官方目录，请更新收藏。");
      setStadium(target);
      const next = await api<Venue[]>(`venues/${target.stadium_id}`);
      setVenues(next);
      const project = next.find(
        (v) =>
          v.venue_id === favorite.venue_id &&
          v.category_id === favorite.category_id,
      );
      if (!project) throw new Error("该收藏项目已发生变化，请重新选择。");
      await loadSlots(project);
    });
  }

  async function toggleFavorite(value: Venue | Favorite, enabled: boolean) {
    const {
      stadium_id,
      venue_id,
      category_id,
      stadium_name,
      project_name,
      campus,
    } = value;
    await run("保存收藏", async () => {
      applyConfig(
        await api<Config>("config/favorite", {
          favorite: {
            stadium_id,
            venue_id,
            category_id,
            stadium_name,
            project_name,
            campus,
          },
          enabled,
        }),
      );
      setNotice(enabled ? "已添加到常用场馆。" : "已移除收藏。");
    });
  }

  async function login() {
    setQrVersion((v) => v + 1);
    await run("准备扫码", async () =>
      setSession(await api<Session>("login/start", {})),
    );
  }
  async function passwordLogin() {
    if (!loginAccount.trim() || !loginPassword) return;
    const password = loginPassword;
    setLoginPassword("");
    setLoginCaptcha("");
    await run("账号密码登录", async () => {
      setSession(await api<Session>("login/password/start", {
        username: loginAccount.trim(), password, remember: rememberPassword,
      }));
    });
  }
  async function confirmLoginCaptcha() {
    if (!loginCaptcha.trim()) return;
    const code = loginCaptcha.trim();
    setLoginCaptcha("");
    await run("校验登录验证码", async () =>
      setSession(await api<Session>("login/password/confirm", { code })),
    );
  }
  async function restore() {
    await run("恢复会话", async () => {
      const result = await api<Session>("login/restore", {});
      setSession(result);
      if (result.status === "connected" && configReady)
        await loadDirectory(config.preferences);
    });
  }

  async function prepareBooking(slot: Slot) {
    setNotice("");
    setChallenge(null);
    await run("预约资格核验", async () => {
      const value = await api<Challenge>("booking/prepare", {
        token: slot.slot_token,
      });
      setCode(value.suggestion);
      setChallenge(value);
    });
  }
  async function submitBooking() {
    if (!challenge) return;
    const current = challenge;
    setChallenge(null);
    await run("提交预约", async () => {
      const result = await api<{ message: string }>("booking/submit", {
        challenge: current.challenge,
        code,
      });
      setNotice(result.message);
      setPage("orders");
      await loadOrders(1);
    });
  }

  async function dismissBooking() {
    const current = challenge;
    setChallenge(null);
    if (current)
      await run("关闭预约确认", async () => {
        await api("booking/dismiss", { token: current.challenge });
      });
  }

  async function loadOrders(index: number) {
    const value = await api<{
      page: number;
      records: Order[];
      has_more: boolean;
    }>(`orders?page=${index}`);
    setOrders(value.records);
    setOrderPage(value.page);
    setOrderMore(value.has_more);
  }
  async function refreshOrders(index = 1) {
    setSelectedOrder(null);
    setDetails(null);
    await run("查询官方订单", () => loadOrders(index));
  }
  function navigate(target: Page) {
    if (busy || challenge) return;
    const fromIdx = PAGE_ORDER.indexOf(page);
    const toIdx = PAGE_ORDER.indexOf(target);
    if (target !== page) {
      setWipeDir(toIdx >= fromIdx ? "wipe-fwd" : "wipe-back");
    }
    setPage(target);
    window.scrollTo(0, 0);
    setError("");
    setNotice("");
    if (target === "orders" && connected) void refreshOrders();
  }
  async function openOrder(order: Order) {
    setSelectedOrder(order);
    setDetails(null);
    await run("核对订单详情", async () =>
      setDetails(await api<OrderDetails>(`orders/${order.token}`)),
    );
  }
  async function cancelOrder() {
    const item = cancelDetail;
    setCancelDetail(null);
    if (!item?.cancel_token || !selectedOrder) return;
    setNotice("");
    await run("取消预约", async () => {
      const result = await api<{ message: string }>("orders/cancel", {
        token: item.cancel_token,
      });
      setNotice(result.message);
      setDetails(await api<OrderDetails>(`orders/${selectedOrder.token}`));
      await loadOrders(orderPage);
    });
  }
  async function savePreferences() {
    await run("保存配置", async () => {
      const next = await api<Config>("config/preferences", draft);
      applyConfig(next);
      setNotice("本地配置已保存。");
      if (connected) await loadDirectory(next.preferences);
    });
  }
  async function resetPreferences() {
    setConfirmReset(false);
    await run("恢复默认配置", async () => {
      const next = await api<Config>("config/reset", {});
      applyConfig(next);
      setNotice("已恢复默认配置。");
      if (connected) await loadDirectory(next.preferences);
    });
  }
  function edit<K extends keyof Preferences>(key: K, value: Preferences[K]) {
    setDraft((previous) => ({ ...previous, [key]: value }));
  }

  const campusOptions = [...new Set(allStadiums.map((s) => s.campus))];
  const visibleStadiums = stadiums.filter(
    (s) =>
      (!campus || s.campus === campus) &&
      (!search || `${s.name}${s.location}`.includes(search)),
  );
  const visibleVenues = venues.filter(
    (v) => !category || v.category_id === category,
  );
  const dateOptions = [
    ...new Set(inventory?.slots.map((s) => s.date) || []),
  ].sort();
  const filteredSlots = (inventory?.slots || []).filter(
    (s) => (!date || s.date === date) && (!available || s.remaining > 0),
  );
  const pageCount = Math.max(1, Math.ceil(filteredSlots.length / PAGE_SIZE));
  const shownSlots = filteredSlots.slice(
    (Math.min(slotPage, pageCount) - 1) * PAGE_SIZE,
    Math.min(slotPage, pageCount) * PAGE_SIZE,
  );
  const favoriteSelected =
    venue &&
    config.favorites.some(
      (f) => f.stadium_id === venue.stadium_id && f.venue_id === venue.venue_id,
    );
  const screenTitle = {
    venues: "场馆预约",
    tasks: "定时预约任务",
    orders: "我的预约",
    settings: "本地设置",
  }[page];

  return (
    <>
      <div className="bg-stage" aria-hidden="true">
        <div className="bg-image" />
        <div className="bg-grain" />
        <div className="bg-scrim" />
        <div className="aura-bg">
          <div className="aura-blob b1" />
          <div className="aura-blob b2" />
        </div>
      </div>
      <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">
            <Activity size={26} strokeWidth={1.8} />
          </div>
          <div>
            <strong>SportMate</strong>
            <span>厦大运动助手</span>
          </div>
        </div>
        <nav aria-label="主导航" ref={navRef}>
          <div
            className={`nav-slide-indicator ${navSlide.ready ? "ready" : ""}`}
            aria-hidden="true"
            style={{
              transform: `translate3d(0, ${navSlide.top}px, 0)`,
              height: `${navSlide.height}px`,
            }}
          />
          {(
            [
              { key: "venues", label: "场馆预约", icon: LayoutGrid },
              { key: "tasks", label: "定时任务", icon: CalendarClock },
              { key: "orders", label: "我的预约", icon: Ticket },
              { key: "settings", label: "本地设置", icon: Settings2 },
            ] as const
          ).map((item) => (
            <button
              key={item.key}
              className={`nav-item ${page === item.key ? "active" : ""}`}
              aria-current={page === item.key ? "page" : undefined}
              onClick={() => navigate(item.key)}
              disabled={!!busy || !!challenge}
            >
              <item.icon size={18} strokeWidth={1.6} />
              <span>{item.label}</span>
            </button>
          ))}
        </nav>
        <div className="sidebar-footer">
          <div className="session-indicator">
            <span
              className={`connection-dot ${connected ? "connected" : ""}`}
            />
            <div>
              <strong>{connected ? "已连接学校系统" : "未连接学校系统"}</strong>
              <small>本地应用</small>
            </div>
          </div>
        </div>
      </aside>
      <div className="main-shell">
        <header className="topbar">
          <div>
            <h1>{screenTitle}</h1>
            <span className="top-caption">厦门大学体育场馆</span>
          </div>
          <div className="top-actions">
            <button
              className="icon-button notification-button"
              aria-label={`预约通知${taskInbox.inbox.unread ? `，${taskInbox.inbox.unread} 条未读` : ""}`}
              title="预约结果通知"
              onClick={() => navigate("tasks")}
            >
              <Bell size={18} />
              {taskInbox.inbox.unread > 0 && (
                <span className="notification-count">
                  {Math.min(99, taskInbox.inbox.unread)}
                </span>
              )}
            </button>
            <span className="connection-label">
              <span
                className={`connection-dot ${connected ? "connected" : ""}`}
              />
              {connected ? "账号已验证" : "需要登录"}
            </span>
            <button
              className="icon-button"
              aria-label="打开本地设置"
              title="本地设置"
              onClick={() => navigate("settings")}
            >
              <Settings2 size={19} />
            </button>
          </div>
        </header>
        <main className="content">
          {error && (
            <div role="alert" className="message error">
              <CircleHelp size={17} />
              <span>{error}</span>
              <button
                className="icon-button"
                aria-label="关闭错误提示"
                onClick={() => setError("")}
              >
                <X size={16} />
              </button>
            </div>
          )}
          {notice && (
            <div role="status" className="message notice">
              <Check size={17} />
              <span>{notice}</span>
              <button
                className="icon-button"
                aria-label="关闭提示"
                onClick={() => setNotice("")}
              >
                <X size={16} />
              </button>
            </div>
          )}
          {busy && (
            <div role="status" className="loading-status">
              <RefreshCw size={15} className="spin" />
              {busy}…
            </div>
          )}
          {page !== "tasks" && taskInbox.inbox.unread > 0 && (
            <div className="message notice">
              <Bell size={17} />
              <span>
                {taskInbox.inbox.unread} 条未读预约通知 ·{" "}
                {taskInbox.inbox.records[0]?.title}
              </span>
              <button className="text-button" onClick={() => navigate("tasks")}>
                查看通知
              </button>
            </div>
          )}
          {!connected && page !== "settings" && page !== "tasks" && (
            <section className="panel login-panel">
              <div className="section-heading">
                <div>
                  <h2>登录厦大统一身份认证</h2>
                  <p>{session.message}</p>
                </div>
                <ShieldCheck size={24} />
              </div>
              <div className="login-body">
                {!authenticating && (
                  <form className="password-login" onSubmit={(event) => {
                    event.preventDefault();
                    void passwordLogin();
                  }}>
                    <label>学校账号
                      <input aria-label="学校账号" autoComplete="username" maxLength={100}
                        placeholder="学号或工号" value={loginAccount}
                        onChange={(event) => setLoginAccount(event.target.value)} required />
                    </label>
                    <label>密码
                      <input aria-label="学校密码" type="password" autoComplete="current-password" maxLength={32}
                        value={loginPassword} onChange={(event) => setLoginPassword(event.target.value)} required />
                    </label>
                    <label className="check-label">
                      <input type="checkbox" checked={rememberPassword}
                        onChange={(event) => setRememberPassword(event.target.checked)} />
                      加密保存密码，用于自动重新登录
                    </label>
                    <button className="primary" type="submit" disabled={!!busy || !loginAccount.trim() || !loginPassword}>
                      账号密码登录
                    </button>
                  </form>
                )}
                {session.password_captcha_ready && (
                  <form className="password-login" onSubmit={(event) => {
                    event.preventDefault();
                    void confirmLoginCaptcha();
                  }}>
                    <label>学校登录验证码
                      <img className="login-captcha" src={`/api/login/password/captcha?v=${session.generation ?? 0}`}
                        alt="学校登录验证码" />
                      <input aria-label="学校登录验证码" value={loginCaptcha}
                        onChange={(event) => setLoginCaptcha(event.target.value)} maxLength={10} required />
                    </label>
                    <button className="primary" type="submit" disabled={!!busy || !loginCaptcha.trim()}>确认登录</button>
                  </form>
                )}
                {session.qr_ready && (
                  <div className="qr-box">
                    <img
                      src={`/api/login/qr?v=${qrVersion}`}
                      alt="厦大统一身份认证二维码"
                    />
                    <span>企业微信扫一扫</span>
                  </div>
                )}
                <div className="actions">
                  {!authenticating && (
                    <button
                      disabled={!!busy}
                      onClick={login}
                    >
                      获取登录二维码
                    </button>
                  )}
                  {(session.saved_session || session.saved_password) && !authenticating && (
                    <button disabled={!!busy} onClick={restore}>
                      恢复已保存会话
                    </button>
                  )}
                  {authenticating && (
                    <button
                      disabled={!!busy}
                      onClick={() =>
                        run("取消认证", async () =>
                          setSession(await api<Session>("login/cancel", {})),
                        )
                      }
                    >
                      取消登录
                    </button>
                  )}
                </div>
              </div>
            </section>
          )}
          <div key={page} className={`page-stage ${wipeDir}`}>
          {page === "venues" && (
            <>
              <div className="overview-grid">
                <section className="metric">
                  <div className="metric-head">
                    <span>校区</span>
                    <MapPin size={18} />
                  </div>
                  <strong>
                    <KpiNumber value={connected ? campusOptions.length : null} />
                  </strong>
                  <small>{campusOptions.join(" · ") || "登录后获取"}</small>
                </section>
                <section className="metric">
                  <div className="metric-head">
                    <span>运动类型</span>
                    <Dumbbell size={18} />
                  </div>
                  <strong>
                    <KpiNumber value={connected ? categories.length : null} />
                  </strong>
                  <small>学校官方分类</small>
                </section>
                <section className="metric">
                  <div className="metric-head">
                    <span>场馆</span>
                    <LayoutGrid size={18} />
                  </div>
                  <strong>
                    <KpiNumber value={connected ? allStadiums.length : null} />
                  </strong>
                  <small>当前账号可见</small>
                </section>
                <section className="metric">
                  <div className="metric-head">
                    <span>当前项目有余量</span>
                    <Clock size={18} />
                  </div>
                  <strong>
                    <KpiNumber
                      value={
                        inventory
                          ? inventory.slots.filter((s) => s.remaining > 0).length
                          : null
                      }
                    />
                  </strong>
                  <small>
                    {venue
                      ? `${venue.project_name} · 场次`
                      : "选择运动项目后查询"}
                  </small>
                </section>
              </div>
              {config.favorites.length > 0 && (
                <section className="panel favorite-panel">
                  <div className="section-heading">
                    <h2>常用场馆</h2>
                    <button
                      className="text-button"
                      onClick={() => navigate("settings")}
                    >
                      管理收藏 <ChevronRight size={15} />
                    </button>
                  </div>
                  <div className="favorite-grid">
                    {config.favorites.map((f) => (
                      <button
                        className="favorite-card"
                        key={`${f.stadium_id}-${f.venue_id}`}
                        disabled={!connected || !!busy}
                        onClick={() => openFavorite(f)}
                      >
                        <Heart size={17} />
                        <span>
                          <strong>{f.stadium_name}</strong>
                          <small>
                            {f.campus} · {f.project_name}
                          </small>
                        </span>
                        <ChevronRight size={17} />
                      </button>
                    ))}
                  </div>
                </section>
              )}
              <div className="workspace-grid">
                <section className="panel directory">
                  <div className="section-heading">
                    <div>
                      <h2>选择场馆</h2>
                      <p>从官方目录筛选</p>
                    </div>
                    <button
                      className="icon-button"
                      aria-label="刷新场馆目录"
                      title="刷新场馆目录"
                      disabled={!connected || !!busy}
                      onClick={() => run("刷新场馆目录", () => loadDirectory())}
                    >
                      <RefreshCw size={17} />
                    </button>
                  </div>
                  <div className="filter-stack">
                    <label>
                      校区
                      <select
                        aria-label="校区"
                        disabled={!connected || !!busy}
                        value={campus}
                        onChange={(e) => changeCampus(e.target.value)}
                      >
                        <option value="">全部校区</option>
                        {campusOptions.map((c) => (
                          <option key={c}>{c}</option>
                        ))}
                      </select>
                    </label>
                    <label>
                      运动类型
                      <select
                        aria-label="运动类型"
                        disabled={!connected || !!busy}
                        value={category}
                        onChange={(e) => changeCategory(e.target.value)}
                      >
                        <option value="">全部运动</option>
                        {categories.map((c) => (
                          <option key={c.category_id} value={c.category_id}>
                            {c.name}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="searchbox">
                      <Search size={16} />
                      <input
                        placeholder="搜索场馆"
                        aria-label="搜索场馆"
                        value={search}
                        disabled={!connected}
                        onChange={(e) => setSearch(e.target.value)}
                      />
                    </label>
                  </div>
                  <div className="list-caption">
                    <span>场馆列表</span>
                    <span>{visibleStadiums.length} 项</span>
                  </div>
                  <div className="stadium-list">
                    {visibleStadiums.map((s) => (
                      <button
                        className={`stadium-item ${stadium?.stadium_id === s.stadium_id ? "selected" : ""}`}
                        key={s.stadium_id}
                        disabled={!!busy}
                        onClick={() => selectStadium(s)}
                      >
                        <div>
                          <strong>{s.name}</strong>
                          <small>
                            <MapPin size={12} />
                            {s.campus}校区
                          </small>
                        </div>
                        <ChevronRight size={16} />
                      </button>
                    ))}
                    {!visibleStadiums.length && (
                      <Empty
                        icon={MapPin}
                        title={connected ? "暂无匹配场馆" : "等待登录"}
                        description={
                          connected
                            ? "调整校区、运动类型或搜索条件。"
                            : "连接学校账号后查看目录。"
                        }
                      />
                    )}
                  </div>
                </section>
                <section className="panel inventory">
                  <div className="section-heading">
                    <div>
                      <h2>{stadium?.name || "场次余量"}</h2>
                      <p>
                        {inventory
                          ? `更新于 ${new Date(inventory.fetched_at).toLocaleString("zh-CN")}`
                          : stadium
                            ? "选择运动项目"
                            : "请选择左侧场馆"}
                      </p>
                    </div>
                    {venue && (
                      <div className="actions">
                        <button
                          className="small"
                          disabled={!!busy || venue.paid}
                          onClick={() => navigate("tasks")}
                        >
                          <CalendarClock size={16} />
                          创建定时任务
                        </button>
                        <button
                          className="icon-button"
                          title="收藏当前项目"
                          aria-label={
                            favoriteSelected ? "取消收藏" : "收藏当前项目"
                          }
                          disabled={!!busy}
                          onClick={() =>
                            toggleFavorite(venue, !favoriteSelected)
                          }
                        >
                          <Heart
                            size={20}
                            fill={favoriteSelected ? "currentColor" : "none"}
                          />
                        </button>
                      </div>
                    )}
                  </div>
                  {stadium && (
                    <div className="project-bar">
                      <label>
                        运动项目
                        <select
                          aria-label="运动项目"
                          value={venue?.venue_id || ""}
                          disabled={!!busy}
                          onChange={(e) => {
                            const v = visibleVenues.find(
                              (item) => item.venue_id === e.target.value,
                            );
                            if (v) void run("获取场次余量", () => loadSlots(v));
                            else {
                              setVenue(null);
                              setInventory(null);
                            }
                          }}
                        >
                          <option value="">请选择运动项目</option>
                          {visibleVenues.map((v) => (
                            <option
                              key={`${v.category_id}-${v.venue_id}`}
                              value={v.venue_id}
                            >
                              {v.project_name}
                              {v.paid ? "（收费）" : ""}
                            </option>
                          ))}
                        </select>
                      </label>
                      <button
                        disabled={!venue || !!busy}
                        onClick={() =>
                          venue && run("刷新余量", () => loadSlots(venue))
                        }
                      >
                        <RefreshCw size={16} />
                        刷新余量
                      </button>
                    </div>
                  )}
                  {inventory ? (
                    <>
                      <div className="inventory-summary">
                        <div>
                          <span>可见场次</span>
                          <strong>{inventory.slots.length}</strong>
                        </div>
                        <div>
                          <span>有余量场次</span>
                          <strong>
                            {
                              inventory.slots.filter((s) => s.remaining > 0)
                                .length
                            }
                          </strong>
                        </div>
                        <div>
                          <span>预约资格</span>
                          <strong className="qualify">
                            {inventory.can_choose === false
                              ? "受限"
                              : inventory.can_choose === true
                                ? "可选"
                                : "待校验"}
                          </strong>
                        </div>
                      </div>
                      {(inventory.minimum_people > 1 || venue?.paid) && (
                        <div className="inline-info">
                          <CircleHelp size={16} />
                          {venue?.paid
                            ? "该项目涉及收费，本版本支持查询。"
                            : "该项目需要多人同行，本版本支持查询。"}
                        </div>
                      )}
                      <div className="slot-toolbar">
                        <div
                          className="date-tabs"
                          role="group"
                          aria-label="日期筛选"
                        >
                          <button
                            className={!date ? "chosen" : ""}
                            onClick={() => {
                              setDate("");
                              setSlotPage(1);
                            }}
                          >
                            全部
                          </button>
                          {dateOptions.map((d) => (
                            <button
                              key={d}
                              className={date === d ? "chosen" : ""}
                              onClick={() => {
                                setDate(d);
                                setSlotPage(1);
                              }}
                            >
                              {dateLabel(d)}
                            </button>
                          ))}
                        </div>
                        <label className="checkbox">
                          <input
                            type="checkbox"
                            checked={available}
                            onChange={(e) => {
                              setAvailable(e.target.checked);
                              setSlotPage(1);
                            }}
                          />
                          仅有余量
                        </label>
                      </div>
                      <div className="data-table">
                        <div className="table-head">
                          <span>时段 / 日期</span>
                          <span>场地</span>
                          <span>余量</span>
                          <span>状态</span>
                          <span>费用</span>
                          <span>操作</span>
                        </div>
                        {shownSlots.map((s) => (
                          <div className="table-row" key={s.slot_token}>
                            <div className="slot-time">
                              <strong>{s.time}</strong>
                              <small>{dateLabel(s.date)}</small>
                            </div>
                            <span>{s.area || "—"}</span>
                            <div className="quota">
                              <strong>
                                {s.remaining}
                                <small> / {s.total}</small>
                              </strong>
                              <div className="progress">
                                <i
                                  style={{
                                    width: `${s.total ? Math.min(100, Math.max(0, (s.remaining / s.total) * 100)) : 0}%`,
                                  }}
                                />
                              </div>
                            </div>
                            <StateBadge state={s.status} />
                            <span className="fee">
                              {s.price === null
                                ? "待确认"
                                : s.price === 0
                                  ? "免费"
                                  : `¥${s.price}`}
                            </span>
                            <button
                              className="small primary"
                              disabled={
                                !!busy ||
                                !!challenge ||
                                s.remaining <= 0 ||
                                s.price !== 0 ||
                                !!venue?.paid ||
                                inventory.can_choose === false ||
                                inventory.minimum_people > 1
                              }
                              onClick={() => prepareBooking(s)}
                            >
                              预约
                            </button>
                          </div>
                        ))}
                        {!shownSlots.length && (
                          <Empty
                            title="暂无符合条件的场次"
                            description="切换日期或关闭余量筛选。"
                          />
                        )}
                      </div>
                      <div className="pagination">
                        <span>共 {filteredSlots.length} 条</span>
                        <div>
                          <button
                            className="icon-button"
                            aria-label="上一页场次"
                            disabled={slotPage <= 1}
                            onClick={() => setSlotPage((p) => p - 1)}
                          >
                            <ChevronLeft size={18} />
                          </button>
                          <span>
                            {Math.min(slotPage, pageCount)} / {pageCount}
                          </span>
                          <button
                            className="icon-button"
                            aria-label="下一页场次"
                            disabled={slotPage >= pageCount}
                            onClick={() => setSlotPage((p) => p + 1)}
                          >
                            <ChevronRight size={18} />
                          </button>
                        </div>
                      </div>
                    </>
                  ) : (
                    <Empty
                      title={busy ? "正在获取场馆数据" : "选择运动项目"}
                      description="选择场馆与具体运动项目，查看学校实时返回的开放时段。"
                    />
                  )}
                </section>
              </div>
            </>
          )}
          {page === "tasks" && (
            <TaskCenter
              api={api}
              venue={venue}
              times={[
                ...new Set(inventory?.slots.map((s) => s.time) || []),
              ].sort()}
              connected={connected}
              onChoose={() => navigate("venues")}
              inbox={taskInbox.inbox}
              desktop={taskInbox.desktop}
              permissionMessage={taskInbox.permissionMessage}
              onDesktop={taskInbox.toggleDesktop}
              onRead={taskInbox.markRead}
              onRefreshInbox={taskInbox.refresh}
              onOrders={() => navigate("orders")}
            />
          )}
          {page === "orders" && (
            <>
              <section className="panel">
                <div className="section-heading">
                  <div>
                    <h2>官方预约记录</h2>
                    <p>以学校系统返回的订单状态为准</p>
                  </div>
                  <button
                    disabled={!connected || !!busy}
                    onClick={() => refreshOrders()}
                  >
                    <RefreshCw size={16} />
                    刷新订单
                  </button>
                </div>
                <div className="order-grid">
                  <div className="order-list">
                    {orders.map((o) => (
                      <button
                        key={o.token}
                        className={`order-card ${selectedOrder?.token === o.token ? "selected" : ""}`}
                        disabled={!!busy}
                        onClick={() => openOrder(o)}
                      >
                        <div>
                          <strong>{o.venue || "场馆详情"}</strong>
                          <small>
                            {[o.date, o.time].filter(Boolean).join(" · ") ||
                              "查看官方详情"}
                          </small>
                        </div>
                        <StateBadge state={o.state} />
                        <ChevronRight size={16} />
                      </button>
                    ))}
                    {!orders.length && (
                      <Empty
                        icon={Ticket}
                        title="暂无订单列表"
                        description="登录后刷新订单即可核对预约。"
                      />
                    )}
                    <div className="pagination">
                      <button
                        aria-label="上一页订单"
                        disabled={orderPage <= 1 || !!busy}
                        onClick={() => refreshOrders(orderPage - 1)}
                      >
                        <ChevronLeft size={16} />
                        上一页
                      </button>
                      <span>第 {orderPage} 页</span>
                      <button
                        aria-label="下一页订单"
                        disabled={!orderMore || !!busy}
                        onClick={() => refreshOrders(orderPage + 1)}
                      >
                        下一页
                        <ChevronRight size={16} />
                      </button>
                    </div>
                  </div>
                  <div className="order-detail">
                    <h2>预约详情</h2>
                    {details ? (
                      <>
                        <div className="detail-title">
                          <strong>
                            {details.venue ||
                              selectedOrder?.venue ||
                              "订单详情"}
                          </strong>
                          <StateBadge state={details.state} />
                        </div>
                        {details.details.map((d, i) => (
                          <div
                            className="detail-row"
                            key={`${d.date}-${d.time}-${d.area}-${i}`}
                          >
                            <div>
                              <strong>
                                {d.date} {d.time}
                              </strong>
                              <small>
                                {d.area} · {d.price || "费用待确认"}
                              </small>
                            </div>
                            <StateBadge state={d.state} />
                            {d.cancel_token && (
                              <button
                                className="danger small"
                                disabled={!!busy}
                                onClick={() => setCancelDetail(d)}
                              >
                                取消预约
                              </button>
                            )}
                          </div>
                        ))}
                        {!details.details.length && (
                          <p className="muted">学校未返回活动场次明细。</p>
                        )}
                      </>
                    ) : (
                      <Empty
                        icon={Ticket}
                        title="选择一笔订单"
                        description="在左侧列表中查看具体场次与取消资格。"
                      />
                    )}
                  </div>
                </div>
              </section>
            </>
          )}
          {page === "settings" && (
            <div className="settings-grid">
              <section className="panel">
                <div className="section-heading">
                  <div>
                    <h2>使用偏好</h2>
                    <p>保存在当前设备</p>
                  </div>
                  <Settings2 size={20} />
                </div>
                <div className="setting-row">
                  <div>
                    <strong>界面主题</strong>
                    <small>调整工作台显示</small>
                  </div>
                  <div className="segmented">
                    {(
                      [
                        { value: "light", label: "浅色", icon: Sun },
                        { value: "dark", label: "深色", icon: Moon },
                        { value: "system", label: "跟随系统", icon: Settings2 },
                      ] as const
                    ).map((t) => (
                      <button
                        key={t.value}
                        className={draft.theme === t.value ? "chosen" : ""}
                        onClick={() => edit("theme", t.value)}
                      >
                        <t.icon size={14} />
                        {t.label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="setting-row">
                  <div>
                    <strong>默认校区</strong>
                    <small>进入预约页时的校区</small>
                  </div>
                  <select
                    aria-label="默认校区"
                    value={draft.default_campus}
                    onChange={(e) => edit("default_campus", e.target.value)}
                  >
                    <option value="">全部校区</option>
                    {[
                      ...new Set([
                        ...campusOptions,
                        ...(draft.default_campus ? [draft.default_campus] : []),
                      ]),
                    ].map((c) => (
                      <option key={c}>{c}</option>
                    ))}
                  </select>
                </div>
                <div className="setting-row">
                  <div>
                    <strong>默认运动类型</strong>
                    <small>首次加载场馆时应用</small>
                  </div>
                  <select
                    aria-label="默认运动类型"
                    value={draft.default_category}
                    onChange={(e) => edit("default_category", e.target.value)}
                  >
                    <option value="">全部运动</option>
                    {categories.map((c) => (
                      <option key={c.category_id} value={c.category_id}>
                        {c.name}
                      </option>
                    ))}
                    {draft.default_category &&
                      !categories.some(
                        (c) => c.category_id === draft.default_category,
                      ) && (
                        <option value={draft.default_category}>
                          已保存项目
                        </option>
                      )}
                  </select>
                </div>
                <div className="setting-row">
                  <div>
                    <strong>默认日期筛选</strong>
                    <small>仅在学校返回相应日期时应用</small>
                  </div>
                  <select
                    aria-label="默认日期筛选"
                    value={draft.date_filter}
                    onChange={(e) =>
                      edit(
                        "date_filter",
                        e.target.value as Preferences["date_filter"],
                      )
                    }
                  >
                    <option value="all">全部日期</option>
                    <option value="today">今天</option>
                    <option value="tomorrow">明天</option>
                  </select>
                </div>
                <div className="setting-row">
                  <div>
                    <strong>默认显示有余量</strong>
                    <small>隐藏无名额的场次</small>
                  </div>
                  <label className="switch">
                    <input
                      aria-label="默认显示有余量"
                      type="checkbox"
                      checked={draft.available_only}
                      onChange={(e) => edit("available_only", e.target.checked)}
                    />
                    <span />
                  </label>
                </div>
                <div className="setting-row">
                  <div>
                    <strong>自动恢复和续期会话</strong>
                    <small>启动时恢复会话，过期后使用已加密保存的密码重新认证</small>
                  </div>
                  <label className="switch">
                    <input
                      aria-label="自动恢复和续期会话"
                      type="checkbox"
                      checked={draft.auto_restore}
                      onChange={(e) => edit("auto_restore", e.target.checked)}
                    />
                    <span />
                  </label>
                </div>
                <div className="actions settings-actions">
                  <button
                    className="primary"
                    disabled={!!busy}
                    onClick={savePreferences}
                  >
                    保存配置
                  </button>
                  <button
                    disabled={!!busy}
                    onClick={() => setConfirmReset(true)}
                  >
                    恢复默认配置
                  </button>
                </div>
              </section>
              <div className="settings-side">
                <section className="panel">
                  <div className="section-heading">
                    <h2>账号与连接</h2>
                    <ShieldCheck size={20} />
                  </div>
                  <div className="account-status">
                    <span
                      className={`connection-dot ${connected ? "connected" : ""}`}
                    />
                    {connected ? "学校会话有效" : session.message}
                  </div>
                  <p className="muted">
                    {session.checked_at
                      ? `最近验证 ${new Date(session.checked_at).toLocaleString("zh-CN")}`
                      : "使用学校统一身份认证"}
                  </p>
                  {session.saved_password && (
                    <div className="actions">
                      <span className="muted">已加密保存学校密码</span>
                      <button disabled={!!busy} onClick={() =>
                        run("清除保存的密码", async () => setSession(await api<Session>("login/password/forget", {})))}>
                        忘记密码
                      </button>
                    </div>
                  )}
                  {connected || session.saved_session ? (
                    <button
                      disabled={!!busy}
                      onClick={() =>
                        run("注销会话", async () =>
                          setSession(await api<Session>("logout", {})),
                        )
                      }
                    >
                      <LogOut size={16} />
                      退出并清除凭据
                    </button>
                  ) : (
                    <button onClick={() => navigate("venues")}>
                      前往登录 <ChevronRight size={16} />
                    </button>
                  )}
                </section>
                <section className="panel">
                  <div className="section-heading">
                    <h2>收藏项目</h2>
                    <span className="muted">{config.favorites.length} 项</span>
                  </div>
                  {config.favorites.map((f) => (
                    <div
                      className="favorite-setting"
                      key={`${f.stadium_id}-${f.venue_id}`}
                    >
                      <div>
                        <strong>{f.stadium_name}</strong>
                        <small>
                          {f.campus} · {f.project_name}
                        </small>
                      </div>
                      <button
                        className="icon-button"
                        aria-label={`移除收藏 ${f.stadium_name} ${f.project_name}`}
                        disabled={!!busy}
                        onClick={() => toggleFavorite(f, false)}
                      >
                        <X size={17} />
                      </button>
                    </div>
                  ))}
                  {!config.favorites.length && (
                    <Empty
                      icon={Heart}
                      title="暂无收藏"
                      description="在场馆详情中点击心形按钮保存常用项目。"
                    />
                  )}
                </section>
              </div>
            </div>
          )}
          </div>
          <footer>
            <span>厦大运动助手</span>
            <span>学校数据与操作以官方系统为准</span>
          </footer>
        </main>
      </div>
      {challenge && (
        <Modal title="确认预约" onClose={dismissBooking}>
          <div className="booking-summary">
            <strong>
              {challenge.slot.stadium} · {challenge.slot.project}
            </strong>
            <span>
              {challenge.slot.date} {challenge.slot.time} ·{" "}
              {challenge.slot.area}
            </span>
            <span className="positive-text">免费预约</span>
          </div>
          <label className="captcha-label">
            学校验证码
            <img
              className="captcha"
              src={challenge.image}
              alt="学校提供的图形验证码"
            />
          </label>
          <label>
            识别结果（可更正）
            <input
              className="code-input"
              aria-label="验证码输入"
              maxLength={4}
              value={code}
              onChange={(e) => setCode(e.target.value)}
              autoFocus
            />
          </label>
          <p className="muted">请核对图像和识别结果，再提交本次预约。</p>
          <div className="dialog-actions">
            <button onClick={dismissBooking}>返回</button>
            <button
              className="primary"
              disabled={!!busy || !/[A-Za-z0-9]{4}/.test(code)}
              onClick={submitBooking}
            >
              确认并提交预约
            </button>
          </div>
        </Modal>
      )}
      {cancelDetail && (
        <Modal title="取消预约" onClose={() => setCancelDetail(null)}>
          <p>
            确认取消 {cancelDetail.date} {cancelDetail.time} ·{" "}
            {cancelDetail.area} 的免费预约？
          </p>
          <div className="dialog-actions">
            <button onClick={() => setCancelDetail(null)}>返回</button>
            <button className="danger" onClick={cancelOrder}>
              确认取消
            </button>
          </div>
        </Modal>
      )}
      {confirmReset && (
        <Modal title="恢复默认配置" onClose={() => setConfirmReset(false)}>
          <p>将恢复主题、筛选偏好并清空收藏项目。</p>
          <div className="dialog-actions">
            <button onClick={() => setConfirmReset(false)}>返回</button>
            <button className="danger" onClick={resetPreferences}>
              恢复默认
            </button>
          </div>
        </Modal>
      )}
      </div>
    </>
  );
}
