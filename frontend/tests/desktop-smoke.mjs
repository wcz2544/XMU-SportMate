import assert from "node:assert/strict";
import { _electron as electron } from "playwright";
import { resolve } from "node:path";
import { mkdir, writeFile } from "node:fs/promises";
import { spawn, spawnSync } from "node:child_process";

const project = resolve(import.meta.dirname, "../..");
const evidence = resolve(process.env.SPORTMATE_UI_EVIDENCE);
const data = resolve(process.env.SPORTMATE_DESKTOP_DATA_DIR);
const packaged = Boolean(process.env.SPORTMATE_PACKAGED_EXE);
const live = process.env.SPORTMATE_LIVE_READ === "1";
const executablePath = packaged
  ? resolve(process.env.SPORTMATE_PACKAGED_EXE)
  : resolve(project, process.platform === "darwin"
      ? "desktop/node_modules/electron/dist/Electron.app/Contents/MacOS/Electron"
      : "desktop/node_modules/electron/dist/electron.exe");
await mkdir(evidence, { recursive: true });
const electronApp = await electron.launch({
  executablePath,
  args: packaged ? [] : [resolve(project, "desktop")],
  env: { ...process.env, SPORTMATE_DESKTOP_DATA_DIR: data },
  cwd: project,
  timeout: 90000,
});
let base;
const report = { packaged, live };
try {
  const page = await electronApp.firstWindow({ timeout: 90000 });
  await page.waitForLoadState("domcontentloaded");
  await page.getByText("本地应用", { exact: true }).waitFor();
  base = new URL(page.url()).origin;
  const errors = [];
  page.on("pageerror", err => errors.push(err.message));
  const call = (route, method = "GET") => page.evaluate(async ({route, method}) => {
    const response = await fetch("/api/" + route, { method, headers: { "X-SportMate": "local" } });
    return { status: response.status, data: await response.json() };
  }, { route, method });
  assert.equal((await fetch(base + "/api/state")).status, 403);
  assert.equal((await fetch(base + "/")).status, 403);
  assert.deepEqual((await call("desktop/health")).data, { ready: true, version: "1.4.0" });
  report.localTokenProtected = true;

  const taskData = (await call("tasks")).data;
  assert.equal(taskData.monitoring_supported, process.platform === "darwin");
  if (!live && taskData.monitoring_supported) {
    await page.getByRole("button", { name: "定时任务", exact: true }).click();
    await page.getByLabel("运行方式").selectOption("daily");
    assert.equal(await page.getByLabel("每日开始时间（北京时间）").inputValue(), "07:02");
    assert.equal(await page.getByLabel("每轮间隔（分钟）").inputValue(), "3");
    assert.equal(await page.getByLabel("捡漏轮数").inputValue(), "10");
    report.dailyMonitoringDefaults = true;
  }

  if (live) {
    let state = (await call("state")).data;
    if (state.status !== "connected") {
      assert.ok(state.saved_session, "encrypted session unavailable");
      const restored = await call("login/restore", "POST");
      assert.equal(restored.data.status, "connected");
    }
    const catalog = (await call("catalog")).data;
    assert.ok(catalog.categories.length && catalog.stadiums.length);
    const stadium = catalog.stadiums.find(s => s.name.includes("乒乓球") && s.campus === "翔安");
    assert.ok(stadium);
    const projects = (await call("venues/" + stadium.stadium_id)).data;
    assert.ok(projects.length);
    const slots = (await call("slots/" + stadium.stadium_id + "/" + projects[0].venue_id)).data;
    assert.ok(slots.slots.length);
    const orders = await call("orders");
    assert.equal(orders.status, 200);
    report.realRead = { categories: catalog.categories.length, stadiums: catalog.stadiums.length,
      projects: projects.length, slots: slots.slots.length, orderQuery: orders.status };
    await page.reload();
    await page.getByLabel("校区", { exact: true }).waitFor({timeout: 45000});
    await page.getByLabel("校区", { exact: true }).selectOption("翔安");
    const category = catalog.categories.find(c => c.name.includes("乒乓球"));
    assert.ok(category);
    await page.getByLabel("运动类型", { exact: true }).selectOption(category.category_id);
    await page.getByRole("button", { name: stadium.name, exact: false }).first().click({timeout: 45000});
    await page.locator(".table-row").first().waitFor({timeout: 30000});
  }

  await page.screenshot({ path: resolve(evidence, live ? "desktop-live.png" : "desktop-offline.png") });
  await electronApp.evaluate(({BrowserWindow}) => BrowserWindow.getAllWindows()[0].close());
  await page.waitForTimeout(500);
  assert.equal(await electronApp.evaluate(({BrowserWindow}) => BrowserWindow.getAllWindows()[0].isVisible()), false);
  assert.equal((await call("desktop/health")).status, 200);
  report.trayHideKeepsBackend = true;

  if (!live) {
    // Observe actual native notification dispatch without overriding its behavior.
    await electronApp.evaluate(({Notification}) => {
      globalThis.sportmateNativeNotice = { supported: Notification.isSupported(), calls: 0, shown: 0, failed: 0 };
      const original = Notification.prototype.show;
      Notification.prototype.show = function () {
        globalThis.sportmateNativeNotice.calls++;
        this.on("show", () => globalThis.sportmateNativeNotice.shown++);
        this.on("failed", (_event, error) => {
          globalThis.sportmateNativeNotice.failed++;
          globalThis.sportmateNativeNotice.error = String(error || "System notification denied").slice(0, 200);
        });
        return original.call(this);
      };
    });
    // Local-only fixture: no saved school login, so the scheduled job safely fails.
    const py = spawnSync(process.env.SPORTMATE_BACKEND_PYTHON, ["-c", [
      "import sys,datetime",
      "from backend.tasks import TaskStore,TaskSpec,BEIJING",
      "now=datetime.datetime.now(BEIJING)",
      "spec=TaskSpec(stadium_id='1',venue_id='2',category_id='3',run_at=now+datetime.timedelta(seconds=12),target_date=now.date()+datetime.timedelta(days=1),preferred=['09:00-10:00'],confirmed=True)",
      "scope=dict(stadium_id='1',venue_id='2',category_id='3',stadium_name='离线测试场馆',project_name='测试项目',campus='翔安')",
      "TaskStore(sys.argv[1]).create(spec,scope,'offline-fixture')",
    ].join("\n"), resolve(data,"tasks.sqlite3")], { cwd: project, encoding: "utf8" });
    assert.equal(py.status, 0, py.stderr);
    let records;
    let power;
    const guardDeadline = Date.now() + 8000;
    do {
      await page.waitForTimeout(250);
      const response = await call("tasks");
      power = response.data.power;
    } while (!power?.active && Date.now() < guardDeadline);
    assert.ok(power?.supported && power?.active && !power?.error, "native sleep assertion was not acquired");
    report.powerAcquired = true;
    const deadline = Date.now() + 25000;
    do {
      await page.waitForTimeout(700);
      records = (await call("tasks")).data.records;
    } while (records[0]?.state !== "failed" && Date.now() < deadline);
    assert.equal(records[0].state, "failed");
    assert.equal((await call("notifications")).data.records[0].state, "failed");
    assert.equal(await electronApp.evaluate(({BrowserWindow}) => BrowserWindow.getAllWindows()[0].isVisible()), false);
    report.backgroundTaskAndInbox = true;
    await page.waitForTimeout(5000);
    power = (await call("tasks")).data.power;
    assert.ok(power?.supported && !power?.active && !power?.error, "native sleep assertion was not released");
    report.powerReleased = true;
    report.nativeNotice = await electronApp.evaluate(() => globalThis.sportmateNativeNotice);
    if (report.nativeNotice.supported) assert.ok(report.nativeNotice.calls >= 1);
    if (process.platform === "darwin") {
      assert.equal(await electronApp.evaluate(({app}) => app.dock.getBadge()), "1");
      assert.equal((await call("notifications/read", "POST")).data.unread, 0);
      await page.waitForTimeout(3500);
      assert.equal(await electronApp.evaluate(({app}) => app.dock.getBadge()), "");
      report.macUnreadBadge = true;
    }
    // A second application launch must focus the existing hidden window.
    const duplicate = spawn(executablePath, packaged ? [] : [resolve(project, "desktop")], {
      cwd: project, env: {...process.env, SPORTMATE_DESKTOP_DATA_DIR: data}, windowsHide: true,
      stdio: "ignore",
    });
    const duplicateExit = await new Promise((resolve, reject) => {
      duplicate.once("error", reject);
      duplicate.once("exit", resolve);
    });
    assert.equal(duplicateExit, 0);
    await page.waitForTimeout(700);
    assert.equal(await electronApp.evaluate(({BrowserWindow}) => BrowserWindow.getAllWindows()[0].isVisible()), true);
    report.singleInstance = true;
  }

  await electronApp.evaluate(({app}) => app.emit("activate"));
  assert.equal(await electronApp.evaluate(({BrowserWindow}) => BrowserWindow.getAllWindows()[0].isVisible()), true);
  report.reopen = true;
  assert.deepEqual(errors, []);
} catch (error) {
  const window = await electronApp.firstWindow();
  await window.screenshot({path: resolve(evidence, "desktop-error.png")});
  throw error;
} finally {
  await electronApp.close();
}
if (base) {
  await assert.rejects(fetch(base + "/api/state"));
  report.backendStopped = true;
}
await writeFile(resolve(evidence, live ? "desktop-live.json" : "desktop-offline.json"), JSON.stringify(report, null, 2));
console.log(JSON.stringify(report));
