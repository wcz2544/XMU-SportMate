import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { resolve } from "node:path";
import { chromium } from "playwright";

const base = process.env.SPORTMATE_URL || "http://127.0.0.1:8769";
const evidence = resolve(process.env.SPORTMATE_UI_EVIDENCE || "ui-evidence");
const chrome =
  process.env.SPORTMATE_CHROME ||
  "C:/Program Files/Google/Chrome/Application/chrome.exe";
await mkdir(evidence, { recursive: true });
const browser = await chromium.launch({
  headless: true,
  executablePath: chrome,
});
const context = await browser.newContext({
  viewport: { width: 1440, height: 1000 },
});
const page = await context.newPage();
const errors = [];
const external = [];
page.on("pageerror", (error) => errors.push(error.message));
page.on("request", (request) => {
  if (!request.url().startsWith(base) && !request.url().startsWith("data:"))
    external.push(request.url());
});

const prefs = {
  theme: "light",
  default_campus: "",
  default_category: "",
  date_filter: "all",
  available_only: false,
  auto_restore: false,
};
let config = { schema_version: 1, preferences: { ...prefs }, favorites: [] };
let orderState = "active";
let writes = 0;
let cancelWrites = 0;
let sessionState = "signed_out";
const categories = [
  { category_id: "2", name: "乒乓球" },
  { category_id: "3", name: "羽毛球" },
  { category_id: "8", name: "健身房" },
  { category_id: "9", name: "网球" },
];
const stad = [
  {
    stadium_id: "1",
    name: "翔安校区乒乓球室",
    campus: "翔安",
    location: "爱秋体育馆",
  },
  {
    stadium_id: "2",
    name: "思明校区风雨球馆",
    campus: "思明",
    location: "演武场",
  },
  {
    stadium_id: "3",
    name: "翔安校区羽毛球场",
    campus: "翔安",
    location: "体育馆",
  },
  {
    stadium_id: "4",
    name: "漳州校区网球场",
    campus: "漳州",
    location: "运动区",
  },
  {
    stadium_id: "5",
    name: "思明校区健身房",
    campus: "思明",
    location: "体育馆",
  },
];
const categoryIds = { 1: "2", 2: "3", 3: "3", 4: "9", 5: "8" };
const projects = (id) => [
  {
    stadium_id: id,
    venue_id: `1${id}`,
    category_id: categoryIds[id],
    stadium_name: stad.find((s) => s.stadium_id === id).name,
    project_name: categories.find((c) => c.category_id === categoryIds[id])
      .name,
    campus: stad.find((s) => s.stadium_id === id).campus,
    paid: false,
  },
];
function day(offset) {
  const d = new Date();
  d.setDate(d.getDate() + offset);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
const slots = Array.from({ length: 32 }, (_, i) => ({
  slot_token: `fixture-slot-${i}`,
  date: day(i < 8 ? 0 : 1),
  time: i % 2 ? "10:30-12:00" : "09:00-10:30",
  area: String((i % 8) + 1).padStart(2, "0"),
  remaining: i % 4 ? 1 : 0,
  total: 1,
  booked: i % 4 ? 0 : 1,
  status: i % 4 ? "available" : "full",
  price: 0,
}));
const image =
  "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII=";

// All school responses and booking/cancel operations below are simulated.
await page.route("**/api/**", async (route) => {
  const url = new URL(route.request().url());
  const path = url.pathname.replace("/api/", "");
  const data = route.request().postDataJSON();
  let value;
  if (path === "state")
    value = {
      status: sessionState,
      message:
        sessionState === "connected"
          ? "登录成功，学校会话已验证。"
          : "请使用企业微信登录。",
      qr_ready: false,
      saved_session: true,
      checked_at:
        sessionState === "connected" ? new Date().toISOString() : null,
    };
  else if (path === "login/restore") {
    sessionState = "connected";
    value = {
      status: sessionState,
      message: "登录成功，学校会话已验证。",
      qr_ready: false,
      saved_session: true,
      checked_at: new Date().toISOString(),
    };
  } else if (path === "notifications") value = { unread: 0, records: [] };
  else if (path === "tasks") value = { records: [] };
  else if (path === "config") value = config;
  else if (path === "config/preferences") {
    config = { ...config, preferences: data };
    value = config;
  } else if (path === "config/favorite") {
    config = {
      ...config,
      favorites: config.favorites.filter(
        (f) => f.venue_id !== data.favorite.venue_id,
      ),
    };
    if (data.enabled) config.favorites.push(data.favorite);
    value = config;
  } else if (path === "config/reset") {
    config = { schema_version: 1, preferences: { ...prefs }, favorites: [] };
    value = config;
  } else if (path === "catalog") value = { categories, stadiums: stad };
  else if (path.startsWith("stadiums/"))
    value = stad.filter(
      (s) => categoryIds[s.stadium_id] === path.split("/")[1],
    );
  else if (path.startsWith("venues/")) value = projects(path.split("/")[1]);
  else if (path.startsWith("slots/"))
    value = {
      slots,
      fetched_at: new Date().toISOString(),
      can_choose: true,
      minimum_people: 0,
    };
  else if (path === "booking/prepare")
    value = {
      challenge: "fixture-challenge",
      image,
      suggestion: "a2bc",
      expires_in: 120,
      slot: {
        stadium: "翔安校区乒乓球室",
        project: "乒乓球",
        date: day(1),
        time: "09:00-10:30",
        area: "01",
        price: 0,
      },
    };
  else if (path === "booking/submit") {
    assert.equal(data.code, "a2bc");
    writes++;
    value = {
      state: "submitted",
      message: "学校已确认提交成功，官方订单已核对。",
    };
  } else if (path === "orders/cancel") {
    assert.equal(data.token, "fixture-cancel-token");
    cancelWrites++;
    orderState = "cancelled";
    value = { state: "cancelled", message: "学校订单详情已确认取消。" };
  } else if (path === "orders")
    value = {
      page: 1,
      records: [
        {
          token: "fixture-order-token",
          date: day(1),
          time: "09:00-10:30",
          venue: "翔安校区乒乓球室 / 乒乓球",
          state: orderState,
        },
      ],
      has_more: false,
    };
  else if (path === "orders/fixture-order-token")
    value = {
      state: orderState,
      venue: "翔安校区乒乓球室 / 乒乓球",
      details: [
        {
          date: day(1),
          time: "09:00-10:30",
          area: "01",
          state: orderState,
          price: "免费",
          cancel_token: orderState === "active" ? "fixture-cancel-token" : null,
        },
      ],
    };
  else throw new Error(`Unexpected mock API ${path}`);
  await route.fulfill({ json: value });
});

async function ready(locator) {
  await locator.waitFor({ state: "visible", timeout: 10000 });
}
async function noOverflow() {
  assert(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth + 1,
    ),
    "viewport horizontally overflows",
  );
}
try {
  await page.goto(base + "/");
  await page.getByRole("button", { name: "恢复已保存会话" }).click();
  await ready(
    page.getByRole("button", { name: "翔安校区乒乓球室", exact: false }),
  );
  await page.getByLabel("校区", { exact: true }).selectOption("漳州");
  await ready(
    page.getByRole("button", { name: "漳州校区网球场", exact: false }),
  );
  assert.equal(
    await page
      .getByRole("button", { name: "翔安校区乒乓球室", exact: false })
      .count(),
    0,
  );
  await page.getByLabel("校区", { exact: true }).selectOption("翔安");
  await page.getByLabel("运动类型", { exact: true }).selectOption("2");
  await page
    .getByRole("button", { name: "翔安校区乒乓球室", exact: false })
    .click();
  await ready(page.getByRole("button", { name: "收藏当前项目" }));
  await page.getByRole("button", { name: "收藏当前项目" }).click();
  await ready(page.getByRole("heading", { name: "常用场馆" }));
  await page.getByLabel("仅有余量").check();
  assert.equal(await page.locator(".table-row").count(), 20);
  await page.getByRole("button", { name: "下一页场次" }).click();
  assert.equal(await page.locator(".table-row").count(), 4);
  await page.getByRole("button", { name: "上一页场次" }).click();
  await noOverflow();
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: resolve(evidence, "desktop-light.png"),
    fullPage: false,
  });

  await page
    .locator(".table-row")
    .first()
    .getByRole("button", { name: "预约" })
    .click();
  await ready(page.getByRole("dialog", { name: "确认预约" }));
  assert.equal(
    await page.getByRole("textbox", { name: "验证码输入" }).inputValue(),
    "a2bc",
  );
  await page.getByRole("button", { name: "确认并提交预约" }).click();
  await ready(page.getByRole("heading", { name: "官方预约记录" }));
  await page.locator(".order-card").first().click();
  await ready(page.getByRole("button", { name: "取消预约" }));
  await page.getByRole("button", { name: "取消预约" }).click();
  await page.getByRole("button", { name: "确认取消" }).click();
  await ready(page.getByText("学校订单详情已确认取消。"));
  assert.equal(
    await page
      .locator(".order-detail")
      .getByText("已取消", { exact: true })
      .count(),
    2,
  );
  assert.equal(writes, 1);
  assert.equal(cancelWrites, 1);

  await page.getByRole("button", { name: "本地设置", exact: true }).click();
  await page.screenshot({
    path: resolve(evidence, "settings-light.png"),
    fullPage: false,
  });
  await page.getByRole("button", { name: "深色", exact: true }).click();
  await page.getByLabel("默认校区").selectOption("翔安");
  await page.getByLabel("默认运动类型").selectOption("2");
  await page.getByLabel("默认日期筛选").selectOption("tomorrow");
  await page.getByRole("button", { name: "保存配置" }).click();
  await ready(page.getByText("本地配置已保存。"));
  await page.waitForFunction(
    () => document.documentElement.dataset.theme === "dark",
  );
  await page.reload();
  await page.waitForFunction(
    () =>
      document.querySelector('select[aria-label="校区"]')?.value === "翔安" &&
      document.querySelector('select[aria-label="运动类型"]')?.value === "2",
  );
  assert.equal(
    await page.getByLabel("校区", { exact: true }).inputValue(),
    "翔安",
  );
  assert.equal(
    await page.getByLabel("运动类型", { exact: true }).inputValue(),
    "2",
  );
  await page.locator(".stadium-item").first().click();
  await ready(page.getByRole("button", { name: "取消收藏" }));
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: resolve(evidence, "desktop-dark.png"),
    fullPage: false,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await noOverflow();
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: resolve(evidence, "mobile-dark.png"),
    fullPage: true,
  });
  await page.getByRole("button", { name: "本地设置", exact: true }).click();
  await noOverflow();
  await page.getByRole("button", { name: "恢复默认配置" }).click();
  await page.getByRole("button", { name: "恢复默认", exact: true }).click();
  await ready(page.getByText("已恢复默认配置。"));
  assert.equal(config.favorites.length, 0);
  assert.equal(config.preferences.theme, "light");
  await page.getByRole("button", { name: "场馆预约", exact: true }).click();
  await page.locator(".stadium-item").first().click();
  await ready(page.getByRole("button", { name: "收藏当前项目" }));
  await noOverflow();
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: resolve(evidence, "mobile-light.png"),
    fullPage: true,
  });
  assert.deepEqual(errors, []);
  assert.deepEqual(external, []);
  console.log(
    "UI regression passed: multi-campus, multi-sport, inventory filters and pagination, favorite, single simulated booking/cancel, config persistence/reset, theme, 390px viewport, no external browser requests.",
  );
} finally {
  await browser.close();
}
