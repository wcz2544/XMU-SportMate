import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { resolve } from "node:path";
import { chromium } from "playwright";
const base = process.env.SPORTMATE_URL || "http://127.0.0.1:8769";
const evidence = resolve(process.env.SPORTMATE_UI_EVIDENCE || "ui-evidence");
await mkdir(evidence, { recursive: true });
const browser = await chromium.launch({
  headless: true,
  executablePath:
    process.env.SPORTMATE_CHROME ||
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
});
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
const errors = [];
const external = [];
page.on("pageerror", (error) => errors.push(error.message));
page.on("request", (request) => {
  if (!request.url().startsWith(base) && !request.url().startsWith("data:"))
    external.push(request.url());
});
await page.addInitScript(() => {
  window.__testToasts = [];
  class TestNotification {
    static permission = "default";
    static async requestPermission() {
      TestNotification.permission = "granted";
      return "granted";
    }
    constructor(title, props) {
      window.__testToasts.push({ title, body: props.body });
    }
  }
  Object.defineProperty(window, "Notification", {
    value: TestNotification,
    configurable: true,
  });
});
const stadium = {
  stadium_id: "1",
  name: "翔安校区乒乓球室",
  campus: "翔安",
  location: "爱秋体育馆",
};
const scope = {
  stadium_id: "1",
  venue_id: "2",
  category_id: "2",
  stadium_name: stadium.name,
  project_name: "乒乓球",
  campus: "翔安",
  paid: false,
};
const day = new Date(Date.now() + 86400000 + 8 * 3600000)
  .toISOString()
  .slice(0, 10);
let tasks = [],
  notices = [],
  created = 0,
  cancelled = 0;
const pref = {
  theme: "light",
  default_campus: "",
  default_category: "",
  date_filter: "all",
  available_only: false,
  auto_restore: false,
};
const slots = ["09:00-10:30", "10:30-12:00", "12:00-13:30"].map(
  (time, index) => ({
    slot_token: `fixture-${index}`,
    date: day,
    time,
    area: "01",
    remaining: index ? 1 : 0,
    total: 1,
    booked: index ? 0 : 1,
    status: index ? "available" : "full",
    price: 0,
  }),
);
function notice(task, state, title, message) {
  notices.unshift({
    id: notices.length + 1,
    task_id: task.id,
    created_at: new Date().toISOString(),
    state,
    title,
    message,
    read: false,
  });
}
await page.route("**/api/**", async (route) => {
  const path = new URL(route.request().url()).pathname.replace("/api/", "");
  const body = route.request().postDataJSON();
  let value;
  if (path === "state")
    value = {
      status: "connected",
      message: "已登录",
      qr_ready: false,
      saved_session: true,
    };
  else if (path === "config")
    value = { schema_version: 1, preferences: pref, favorites: [] };
  else if (path === "catalog")
    value = {
      categories: [{ category_id: "2", name: "乒乓球" }],
      stadiums: [stadium],
    };
  else if (path === "venues/1") value = [scope];
  else if (path === "slots/1/2")
    value = {
      slots,
      fetched_at: new Date().toISOString(),
      can_choose: true,
      minimum_people: 0,
    };
  else if (path === "tasks") value = { records: tasks };
  else if (path === "tasks/create") {
    assert.equal(body.confirmed, true);
    assert.deepEqual(body.preferred, ["09:00-10:30"]);
    assert.deepEqual(body.backup, ["10:30-12:00"]);
    assert.ok(body.run_at.endsWith("+08:00"));
    const task = {
      id: `fixture-task-${++created}`,
      scope,
      spec: body,
      state: "queued",
      created_at: new Date().toISOString(),
      started_at: null,
      finished_at: null,
      result: null,
    };
    tasks.unshift(task);
    value = task;
    if (created === 1)
      setTimeout(() => {
        task.state = "success";
        task.started_at = new Date().toISOString();
        task.finished_at = task.started_at;
        task.result = {
          message: "学校已确认提交成功，官方订单已核对。",
          strategy: "backup",
          rank: 1,
          official_confirmed: true,
          slot: { date: day, time: "10:30-12:00", area: "01" },
        };
        notice(task, "success", "预约成功", "测试任务已命中备选时段。");
      }, 2500);
  } else if (path.endsWith("/cancel")) {
    const id = path.split("/")[1];
    const task = tasks.find((t) => t.id === id);
    assert.equal(task.state, "queued");
    task.state = "cancelled";
    task.finished_at = new Date().toISOString();
    task.result = { message: "用户取消待执行任务。" };
    notice(task, "cancelled", "任务已取消", "本地测试任务已取消。");
    cancelled++;
    value = task;
  } else if (path === "notifications")
    value = { unread: notices.filter((n) => !n.read).length, records: notices };
  else if (path === "notifications/read") {
    notices.forEach((n) => (n.read = true));
    value = { unread: 0, records: notices };
  } else throw new Error(`Unexpected mock API: ${path}`);
  await route.fulfill({ json: value });
});
try {
  await page.goto(base + "/");
  await page
    .getByRole("button", { name: "翔安校区乒乓球室", exact: false })
    .click();
  await page.getByRole("button", { name: "创建定时任务" }).click();
  await page.getByRole("button", { name: "启用浏览器通知" }).click();
  await page.getByLabel("官方时段参考").selectOption("09:00-10:30");
  await page.getByRole("button", { name: "加入首选" }).click();
  await page.getByLabel("官方时段参考").selectOption("10:30-12:00");
  await page.getByRole("button", { name: "加入备选" }).click();
  assert.equal(
    await page.getByLabel("首选时段", { exact: true }).inputValue(),
    "09:00-10:30",
  );
  assert.equal(
    await page.getByRole("button", { name: "保存并启用任务" }).isEnabled(),
    false,
  );
  await page.getByLabel("确认定时预约授权").check();
  await page.getByRole("button", { name: "保存并启用任务" }).click();
  await page
    .getByText("备选 1 命中", { exact: true })
    .waitFor({ timeout: 12000 });
  await page
    .getByText("测试任务已命中备选时段。", { exact: true })
    .waitFor({ timeout: 12000 });
  await page.waitForFunction(() => window.__testToasts.length === 1);
  assert.equal(
    await page.evaluate(() => window.__testToasts[0].title),
    "预约成功",
  );
  await page.evaluate(() => scrollTo(0, 0));
  await page.screenshot({ path: resolve(evidence, "mock-task-desktop.png") });
  await page.getByLabel("确认定时预约授权").check();
  await page.getByRole("button", { name: "保存并启用任务" }).click();
  await page.getByRole("button", { name: "取消任务", exact: true }).click();
  await page.getByRole("button", { name: "确认取消任务" }).click();
  await page.getByText("本地测试任务已取消。", { exact: true }).waitFor();
  assert.equal(created, 2);
  assert.equal(cancelled, 1);
  await page.getByRole("button", { name: "全部已读" }).click();
  await page.getByRole("button", { name: "全部已读" }).waitFor();
  assert(notices.every((n) => n.read));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => scrollTo(0, 0));
  assert(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth + 1,
    ),
    "task viewport overflow",
  );
  await page.screenshot({
    path: resolve(evidence, "mock-task-mobile.png"),
    fullPage: true,
  });
  assert.deepEqual(errors, []);
  assert.deepEqual(external, []);
  console.log(
    "Task UI regression passed: ordered preferences, authorization, task creation, simulated fallback result, desktop notification, task cancellation, inbox read status and mobile viewport.",
  );
} finally {
  await browser.close();
}
