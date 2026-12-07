/**
 * 外部節點（規格 8.7、8.8）：mock-relay 的內部／外部兩區、情境表、詳細面板與總覽小燈，
 * 以及 jsdom 驗不到的部分：小燈的實際顏色（getComputedStyle）、總覽卡片等高、360px 不水平捲動。
 * 沒有外部節點的服務（mock-edge-b）畫面不變。mock-relay 切換情境後一律恢復 normal。
 */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { setScenario } from "./support/mocks";
import {
  detailField,
  expectAllLampsHold,
  expectConnection,
  externalCard,
  lampOf,
  openTarget,
  screenshotPath,
  targetCard,
  uniform,
  waitAllLamps,
  waitLamps,
  type LampSnapshot,
} from "./support/ui";

const TARGET = "mock-relay";
const NODES = ["receive", "publish", "deliver"];
const EXTERNALS = ["event-api", "mqtt"];
const IDS = [...NODES, ...EXTERNALS];
const CODE: Record<string, string> = { G: "ok", Y: "degraded", R: "unavailable", 灰: "waiting" };
const ALL_OK = uniform(IDS, lampOf("ok"));

// 規格 8.8 的情境表（順序同 IDS）：[列代稱, 前置情境, 情境, 最終狀態]。
// 先 Y 後 R、Y 後 G 的中間狀態由 examples/tests/test_relay_scenarios.py 逐一觀察；這裡驗證畫面的最終狀態。
const TABLE: [string, string | null, string, string][] = [
  ["normal", null, "normal", "G G G G G"],
  ["api_unreachable", null, "api_unreachable", "G G 灰 R G"],
  ["api_idle_unreachable", null, "api_idle_unreachable", "G G 灰 R G"],
  ["api_idle_unreachable → api_idle_recovered", "api_idle_unreachable", "api_idle_recovered", "G G G G G"],
  ["api_rejected_idle", null, "api_rejected_idle", "G G 灰 R G"],
  ["api_rejected_idle → api_rejected_probe_flap", "api_rejected_idle", "api_rejected_probe_flap", "G G 灰 R G"],
  ["api_rejected_idle → normal", "api_rejected_idle", "normal", "G G G G G"],
  ["mqtt_down", null, "mqtt_down", "G 灰 G G R"],
  ["mqtt_down → normal", "mqtt_down", "normal", "G G G G G"],
];
const FINAL = Object.fromEntries(TABLE.map(([key, , , row]) => [key, row]));

function expectedLamps(row: string): LampSnapshot {
  const codes = row.split(" ");
  return Object.fromEntries(IDS.map((id, i) => [id, lampOf(CODE[codes[i]])]));
}

function style(loc: Locator, prop: string): Promise<string> {
  return loc.evaluate((el, p) => getComputedStyle(el).getPropertyValue(p), prop);
}

// 與 apps/frontend/src/styles.css 的 --lamp-<色>-glow 相同
const GLOW: Record<string, string> = {
  green: "rgba(52, 199, 89, 0.42) 0px 0px 5px 1px",
  red: "rgba(255, 77, 61, 0.45) 0px 0px 5px 1px",
};
// 漸層中間色（--lamp-<色> 的第二個色標）
const GRADIENT_MID: Record<string, string> = { green: "rgb(52, 199, 89)", red: "rgb(255, 77, 61)" };

async function openRelay(page: Page): Promise<void> {
  await openTarget(page, TARGET);
  await waitAllLamps(page, ALL_OK);
  await expectConnection(page, "online");
}

async function scrollWidth(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth);
}

// 之後的測試檔（例如 navigation 的總覽截圖）要看到 mock-relay 已回到綠色：
// 恢復 normal 後等後端拉取到新結果，並等 mqtt 重連後的黃燈窗口過去
test.afterAll(async ({ request }) => {
  await setScenario(request, TARGET, "normal");
  await expect
    .poll(
      async () => {
        const targets = (await (await request.get("/api/targets")).json()) as { id: string; summary_color: string }[];
        return targets.find((t) => t.id === TARGET)?.summary_color;
      },
      { timeout: 30_000, message: "mock-relay 回到綠色" },
    )
    .toBe("green");
});

test.describe("mock-relay 的外部節點", () => {
  test.beforeEach(async ({ page, request }) => {
    await setScenario(request, TARGET, "normal");
    await openRelay(page);
  });

  test.afterEach(async ({ request }) => {
    await setScenario(request, TARGET, "normal");
  });

  test("情境表共 9 列", () => {
    expect(TABLE).toHaveLength(9);
  });

  for (const [key, before, name, row] of TABLE) {
    test(`${key}：${row}`, async ({ page, request }) => {
      if (before !== null) {
        await setScenario(request, TARGET, before);
        await waitAllLamps(page, expectedLamps(FINAL[before]));
      }
      await setScenario(request, TARGET, name);
      const expected = expectedLamps(row);
      await waitAllLamps(page, expected);
      await expectConnection(page, "online");
      await expectAllLampsHold(page, expected);
      if (name === "api_rejected_probe_flap") {
        // 下一次探測連不上：reason 變成 api_unreachable，仍是紅燈
        await expect(externalCard(page, "event-api").locator(".external-reason")).toHaveText("api_unreachable");
        await expect(externalCard(page, "event-api")).toHaveAttribute("data-color", "red");
      }
    });
  }

  test("兩區顯示：標題「內部」「外部」，外部卡片內容", async ({ page }) => {
    await expect(page.locator("h2.section-title")).toHaveText(["內部", "外部"]);
    const ids = await page
      .locator("button.external-card")
      .evaluateAll((els) => els.map((el) => el.getAttribute("data-external-id")));
    expect(ids).toEqual(EXTERNALS);
    // 內部區就是架構圖：外部節點不會出現在架構圖的燈號裡
    expect(await page.locator(".topology button.lamp").count()).toBe(NODES.length);
    const api = externalCard(page, "event-api");
    await expect(api.locator(".external-label")).toHaveText("Event API");
    await expect(api.locator(".external-kind")).toHaveText("http");
    await expect(api.locator(".external-last-status")).toHaveText("last_status = 200");
    await expect(api.locator(".external-reason")).toHaveCount(0);
    const mqtt = externalCard(page, "mqtt");
    await expect(mqtt.locator(".external-label")).toHaveText("MQTT broker");
    await expect(mqtt.locator(".external-kind")).toHaveText("mqtt");
    await expect(mqtt.locator(".external-last-status")).toHaveCount(0);
  });

  test("mqtt_down：mqtt 紅、publish 灰；詳細面板；總覽小燈顏色各自獨立", async ({ page, request }) => {
    await setScenario(request, TARGET, "mqtt_down");
    await waitAllLamps(page, expectedLamps(FINAL["mqtt_down"]));
    await expect(externalCard(page, "mqtt").locator(".external-reason")).toHaveText("disconnected");

    // 被外部擋住的內部節點：說明指出是哪個外部節點
    await page.locator('button.lamp[data-node-id="publish"]').click();
    await expect(detailField(page, "原因")).toHaveText("external_unavailable");
    await expect(detailField(page, "說明")).toHaveText("外部 mqtt 無法使用");
    await expect(detailField(page, "種類")).toHaveCount(0);

    // 選取跨區：點外部卡片，面板切換到外部節點並多一列「種類」
    await externalCard(page, "mqtt").click();
    await expect(externalCard(page, "mqtt")).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator('button.lamp[data-node-id="publish"]')).toHaveAttribute("aria-pressed", "false");
    await expect(detailField(page, "狀態")).toHaveText("unavailable");
    await expect(detailField(page, "原因")).toHaveText("disconnected");
    await expect(detailField(page, "種類")).toHaveText("mqtt");
    await page.screenshot({ path: screenshotPath("relay"), fullPage: true, animations: "disabled" });

    // 總覽：卡片紅（summary），內部小燈綠、外部小燈紅；每個小燈顯示自己的顏色
    await page.goto("/");
    const card = targetCard(page, TARGET);
    await expect(card).toHaveAttribute("data-color", "red");
    const internal = card.locator('.mini-lamp[aria-label^="內部"]');
    const externalLamp = card.locator('.mini-lamp[aria-label^="外部"]');
    await expect(internal).toHaveAttribute("data-color", "green");
    await expect(internal).toHaveAttribute("aria-label", "內部：正常");
    await expect(internal).toHaveAttribute("title", "內部：正常");
    await expect(externalLamp).toHaveAttribute("data-color", "red");
    await expect(externalLamp).toHaveAttribute("aria-label", "外部：異常");
    for (const [lamp, color] of [
      [internal, "green"],
      [externalLamp, "red"],
    ] as const) {
      const dot = lamp.locator(".lamp-dot");
      expect(await style(dot, "box-shadow")).toBe(GLOW[color]);
      expect(await style(dot, "background-image")).toContain(GRADIENT_MID[color]);
      expect(await style(dot, "width")).toBe("10px");
    }
    // 卡片本身的燈號仍是 summary 的紅色
    expect(await style(card.locator(".card-head .lamp-dot"), "box-shadow")).toBe(GLOW.red);
  });

  test("api_rejected_idle：event-api 紅，last_status 404，deliver 被擋住", async ({ page, request }) => {
    await setScenario(request, TARGET, "api_rejected_idle");
    await waitAllLamps(page, expectedLamps(FINAL["api_rejected_idle"]));
    const api = externalCard(page, "event-api");
    await expect(api.locator(".external-reason")).toHaveText("api_rejected");
    await expect(api.locator(".external-last-status")).toHaveText("last_status = 404");
    await api.click();
    await expect(detailField(page, "說明")).toHaveText("連續 3 次失敗：HTTP 404");
    await expect(detailField(page, "種類")).toHaveText("http");
    await page.locator('button.lamp[data-node-id="deliver"]').click();
    await expect(page.locator('button.lamp[data-node-id="deliver"]')).toHaveAttribute("aria-pressed", "true");
    await expect(api).toHaveAttribute("aria-pressed", "false");
    await expect(detailField(page, "說明")).toHaveText("外部 event-api 無法使用");
  });
});

test("沒有外部節點的服務：沒有兩區標題與外部卡片，總覽沒有小燈", async ({ page }) => {
  await openTarget(page, "mock-edge-b");
  await waitLamps(page, uniform(["ingest-worker", "ingest", "infer", "stream", "stream-output", "publish"], lampOf("ok")));
  await expect(page.locator(".section-title")).toHaveCount(0);
  await expect(page.locator(".external-section")).toHaveCount(0);
  await expect(page.locator("button.external-card")).toHaveCount(0);
  await page.goto("/");
  await expect(targetCard(page, "mock-edge-b")).toBeVisible();
  await expect(targetCard(page, "mock-edge-b").locator(".card-lamps")).toHaveCount(0);
  await expect(targetCard(page, TARGET).locator(".mini-lamp")).toHaveCount(2);
  // 只有 mock-relay 有外部節點
  await expect(page.locator("a.target-card .card-lamps")).toHaveCount(1);
});

for (const width of [1280, 360]) {
  test(`總覽寬度 ${width}px：所有卡片同高`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await page.goto("/");
    await expect(targetCard(page, TARGET).locator(".mini-lamp")).toHaveCount(2);
    const heights = await page
      .locator("a.target-card")
      .evaluateAll((els) => els.map((el) => Math.round(el.getBoundingClientRect().height)));
    expect(heights.length).toBeGreaterThan(1);
    expect(new Set(heights).size, `卡片高度 ${heights.join(", ")}`).toBe(1);
  });
}

test.describe("寬度 360px", () => {
  test.use({ viewport: { width: 360, height: 740 } });

  test.afterEach(async ({ request }) => {
    await setScenario(request, TARGET, "normal");
  });

  test("mock-relay 服務畫面與總覽不水平捲動", async ({ page, request }) => {
    await setScenario(request, TARGET, "mqtt_down");
    await openTarget(page, TARGET);
    await waitAllLamps(page, expectedLamps(FINAL["mqtt_down"]));
    expect(await scrollWidth(page)).toBeLessThanOrEqual(360);
    await externalCard(page, "mqtt").click();
    await expect(page.locator("section.node-detail")).toBeVisible();
    expect(await scrollWidth(page)).toBeLessThanOrEqual(360);

    await page.goto("/");
    await expect(targetCard(page, TARGET).locator(".mini-lamp")).toHaveCount(2);
    expect(await scrollWidth(page)).toBeLessThanOrEqual(360);
  });
});
