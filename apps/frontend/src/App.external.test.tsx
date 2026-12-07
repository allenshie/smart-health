// App 整合測試：外部節點（服務畫面分區、外部卡片、選取）。api/client 以 vi.mock 取代。
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { advance, detailRegion, lamp, mockTarget, resetMocks, serve, setHash } from "./test/appHarness";
import { edgeTopology, nodeView, relayTopology, targetDetail } from "./test/fixtures";

vi.mock("./api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api/client")>();
  return {
    ...actual,
    fetchConfig: vi.fn(),
    fetchTargets: vi.fn(),
    fetchTarget: vi.fn(),
    fetchTransitions: vi.fn(),
  };
});

beforeEach(() => {
  resetMocks();
  setHash("#/targets/mock-relay");
});
afterEach(() => {
  vi.useRealTimers();
});

function relayDetail(overrides: Parameters<typeof targetDetail>[0] = {}) {
  return targetDetail({
    id: "mock-relay",
    name: "Mock Relay",
    topology: relayTopology,
    externals: {
      "event-api": nodeView({ metrics: { last_status: 200 } }),
      mqtt: nodeView({
        state: "unavailable",
        reason: "disconnected",
        color: "red",
        since: "2026-11-06T02:32:03Z",
        metrics: { reconnects: 2 },
      }),
    },
    ...overrides,
  });
}

const cardsOf = () => Array.from(document.querySelectorAll<HTMLButtonElement>("button.external-card"));
const card = (id: string) => {
  const c = cardsOf().find((b) => b.getAttribute("data-external-id") === id);
  if (c === undefined) throw new Error(`找不到外部 ${id}`);
  return c;
};

describe("服務畫面：沒有外部節點", () => {
  it("has no 內部/外部 headings and no external cards", async () => {
    serve(targetDetail());
    setHash("#/targets/mock-edge-a");
    render(<App />);
    await advance(0);
    expect(screen.queryByRole("heading", { name: "內部" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "外部" })).toBeNull();
    expect(cardsOf()).toHaveLength(0);
    expect(document.querySelector(".external-section")).toBeNull();
  });
});

describe("服務畫面：有外部節點", () => {
  it("shows both section headings and two external cards", async () => {
    serve(relayDetail());
    render(<App />);
    await advance(0);
    expect(screen.getByRole("heading", { name: "內部" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "外部" })).toBeTruthy();
    expect(cardsOf()).toHaveLength(2);
    for (const c of cardsOf()) expect(c.getAttribute("aria-pressed")).toBe("false");
  });

  it("card shows lamp color, state, label title, kind, reason and last_status", async () => {
    serve(relayDetail());
    render(<App />);
    await advance(0);
    const api = card("event-api");
    expect(api.getAttribute("data-color")).toBe("green");
    expect(api.textContent).toContain("ok");
    expect(api.textContent).toContain("Event API");
    expect(api.querySelector(".external-label")?.getAttribute("title")).toBe("Event API");
    expect(api.textContent).toContain("http");
    expect(api.querySelector(".external-reason")).toBeNull();
    expect(api.querySelector(".external-last-status")?.textContent).toContain("200");

    const mqtt = card("mqtt");
    expect(mqtt.getAttribute("data-color")).toBe("red");
    expect(mqtt.textContent).toContain("unavailable");
    expect(mqtt.textContent).toContain("mqtt");
    expect(mqtt.querySelector(".external-reason")?.textContent).toBe("disconnected");
    expect(mqtt.querySelector(".external-last-status")).toBeNull();
  });

  it("formats last_status like other metrics", async () => {
    serve(relayDetail({ externals: { "event-api": nodeView({ metrics: { last_status: 0.5 } }), mqtt: nodeView() } }));
    render(<App />);
    await advance(0);
    expect(card("event-api").querySelector(".external-last-status")?.textContent).toContain("0.50");
  });

  it("grays the cards and shows 未知 when the target is not online", async () => {
    serve(relayDetail({ connection: "offline", summary_color: "gray" }));
    render(<App />);
    await advance(0);
    for (const c of cardsOf()) {
      expect(c.getAttribute("data-color")).toBe("gray");
      expect(c.querySelector(".external-state")?.textContent).toBe("未知");
    }
  });

  it("grays the cards and shows 未知 on backend failure", async () => {
    serve(relayDetail());
    render(<App />);
    await advance(0);
    mockTarget.mockRejectedValue(new TypeError("Failed to fetch"));
    await advance(5000);
    for (const c of cardsOf()) {
      expect(c.getAttribute("data-color")).toBe("gray");
      expect(c.querySelector(".external-state")?.textContent).toBe("未知");
    }
  });

  it("missing external status shows gray 未知", async () => {
    serve(relayDetail({ externals: {} }));
    render(<App />);
    await advance(0);
    expect(card("mqtt").getAttribute("data-color")).toBe("gray");
    expect(card("mqtt").querySelector(".external-state")?.textContent).toBe("未知");
  });
});

describe("服務畫面：外部節點選取", () => {
  const detailText = () => detailRegion()?.textContent ?? "";

  it("clicking an external card opens the panel with a 種類 row", async () => {
    serve(relayDetail());
    render(<App />);
    await advance(0);
    expect(detailRegion()).toBeNull();
    fireEvent.click(card("event-api"));
    expect(card("event-api").getAttribute("aria-pressed")).toBe("true");
    expect(detailText()).toContain("Event API");
    expect(detailText()).toContain("種類");
    expect(detailText()).toContain("http");
  });

  it("internal node panel has no 種類 row", async () => {
    serve(relayDetail());
    render(<App />);
    await advance(0);
    fireEvent.click(lamp("receive"));
    expect(detailRegion()).not.toBeNull();
    expect(detailText()).not.toContain("種類");
  });

  it("clicking an internal node switches the panel; same card again closes it", async () => {
    serve(relayDetail());
    render(<App />);
    await advance(0);
    fireEvent.click(card("mqtt"));
    expect(detailText()).toContain("MQTT broker");
    fireEvent.click(lamp("publish"));
    expect(detailText()).toContain("Publish");
    expect(detailText()).not.toContain("種類");
    expect(card("mqtt").getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(card("event-api"));
    expect(detailText()).toContain("Event API");
    expect(lamp("publish").getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(card("event-api"));
    expect(detailRegion()).toBeNull();
  });

  it("closes the panel when the selected external disappears from the topology", async () => {
    const fewer = {
      ...relayTopology,
      externals: relayTopology.externals.filter((e) => e.id !== "mqtt"),
      nodes: relayTopology.nodes.map((n) => ({ ...n, externals: n.externals.filter((e) => e !== "mqtt") })),
    };
    serve(relayDetail(), relayDetail({ topology: fewer }));
    render(<App />);
    await advance(0);
    fireEvent.click(card("mqtt"));
    expect(detailRegion()).not.toBeNull();
    await advance(5000);
    expect(detailRegion()).toBeNull();
    expect(cardsOf()).toHaveLength(1);
  });

  it("shows the external_unavailable message in the internal node panel", async () => {
    const nodes = Object.fromEntries(relayTopology.nodes.map((n) => [n.id, nodeView()]));
    nodes.publish = nodeView({
      state: "waiting",
      reason: "external_unavailable",
      message: "外部 mqtt 無法使用",
      color: "yellow",
    });
    serve(relayDetail({ nodes }));
    render(<App />);
    await advance(0);
    fireEvent.click(lamp("publish"));
    expect(detailText()).toContain("外部 mqtt 無法使用");
  });

  it("keeps edge topology working (sanity)", () => {
    expect(edgeTopology.externals).toEqual([]);
  });
});
