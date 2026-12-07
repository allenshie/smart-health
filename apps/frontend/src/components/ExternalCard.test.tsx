import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { nodeView } from "../test/fixtures";
import { ExternalCard } from "./ExternalCard";

const external = { id: "mqtt", label: "MQTT broker", kind: "mqtt" };

function renderCard(props: Partial<Parameters<typeof ExternalCard>[0]> = {}) {
  const node = nodeView({ state: "unavailable", color: "red", reason: "disconnected", metrics: { last_status: 503 } });
  render(<ExternalCard external={external} node={node} online selected={false} onSelect={vi.fn()} {...props} />);
  return screen.getByRole("button");
}

describe("ExternalCard", () => {
  it("shows reason and last_status when trusted", () => {
    const button = renderCard();
    expect(button.textContent).toContain("disconnected");
    expect(button.textContent).toContain("last_status = 503");
  });

  it("keeps showing reason but gray when the target is not online", () => {
    const button = renderCard({ online: false });
    expect(button.getAttribute("data-color")).toBe("gray");
    expect(button.textContent).toContain("disconnected");
  });

  it("hides stale reason and last_status on backend error", () => {
    const button = renderCard({ backendError: true, online: false });
    expect(button.getAttribute("data-color")).toBe("gray");
    expect(button.textContent).not.toContain("disconnected");
    expect(button.textContent).not.toContain("last_status");
  });
});
