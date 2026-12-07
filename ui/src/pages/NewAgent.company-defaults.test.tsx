// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { api, click, render, container } from "./NewAgent.company-defaults.test-support";
import { mergeCompanyAgentDefaults } from "../../../server/src/services/company-agent-defaults";

describe("untouched company Hermes setup", () => {
  it.each([20, 37])("leaves configured %i-turn budgets to the server", async (maxTurnsPerRun) => {
    api.defaults.mockResolvedValue({ adapterType: "hermes_local" });
    await render("hermes_local");
    await click("Finish setup");
    expect(api.hire).toHaveBeenCalled();
    const writes = [...api.create.mock.calls, ...api.update.mock.calls, ...api.hire.mock.calls];
    const configs = writes.map(call => call[1].adapterConfig).filter(config => config);
    expect(configs.length).toBeGreaterThan(0);
    for (const config of configs) {
      expect(config).not.toHaveProperty("maxTurnsPerRun");
      expect(config).not.toHaveProperty("timeoutSec");
      expect(config).not.toHaveProperty("persistSession");
    }
    const config = api.hire.mock.calls[0][1].adapterConfig;
    expect(mergeCompanyAgentDefaults({ adapterType: "hermes_local", adapterConfig: {
      maxTurnsPerRun, timeoutSec: 300, persistSession: false,
    } }, "hermes_local", config)).toMatchObject({ maxTurnsPerRun, timeoutSec: 300, persistSession: false });
  });
  it("preserves explicit saved budgets when completing setup", async () => {
    api.defaults.mockResolvedValue({ adapterType: "hermes_local" });
    const create = api.create.getMockImplementation()!;
    api.create.mockImplementation(async (company, input) => {
      const record = await create(company, input);
      record.adapterType = "hermes_local";
      record.adapterConfig = { hermesCommand: "/synthetic/runner", provider: "synthetic-provider", model: "synthetic-model", maxTurnsPerRun: 7, timeoutSec: 77, persistSession: false, env: { PAPERCLIP_HERMES_COMPANY_CONFIG: "/synthetic/policy.json" } };
      return record;
    });
    await render("hermes_local");
    await click("Finish setup");
    expect(api.hire).toHaveBeenCalledWith("company-1", expect.objectContaining({
      adapterConfig: expect.objectContaining({ hermesCommand: "/synthetic/runner", provider: "synthetic-provider", model: "synthetic-model", maxTurnsPerRun: 7, timeoutSec: 77, persistSession: false, env: { PAPERCLIP_HERMES_COMPANY_CONFIG: "/synthetic/policy.json" } }),
    }));
  });
  it("does not serialize stock limits while the defaults request is pending", async () => {
    api.defaults.mockReturnValue(new Promise(() => {}));
    await render("hermes_local");
    await click("Save & exit");
    expect(api.update).not.toHaveBeenCalled();
    expect(api.hire).not.toHaveBeenCalled();
    expect(container.textContent).toContain("Organization defaults must load");
  });
  it("does not silently fall back when company defaults fail to load", async () => {
    api.defaults.mockRejectedValue(new Error("unavailable"));
    await render("hermes_local");
    await click("Save & exit");
    expect(api.update).not.toHaveBeenCalled();
    expect(api.hire).not.toHaveBeenCalled();
    expect(container.textContent).toContain("Could not load organization defaults");
  });
  it("retains stock Hermes setup without company defaults", async () => {
    await render("hermes_local");
    await click("Finish setup");
    expect(api.hire).toHaveBeenCalledWith("company-1", expect.objectContaining({
      adapterConfig: expect.objectContaining({ maxTurnsPerRun: 1000, persistSession: true }),
    }));
  });
});
