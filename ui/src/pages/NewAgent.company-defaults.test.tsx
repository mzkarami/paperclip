// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { api, click, render, container } from "./NewAgent.company-defaults.test-support";
import { mergeCompanyAgentDefaults } from "../../../server/src/services/company-agent-defaults";

describe("untouched company Hermes setup", () => {
  it.each(["Finish setup", "Save & exit"])("uses stock budgets with launcher-only defaults on %s", async (action) => {
    api.defaults.mockResolvedValue({ adapterType: "hermes_local" });
    const create = api.create.getMockImplementation()!;
    api.create.mockImplementation(async (company, input) => {
      const record = await create(company, input);
      record.adapterConfig = mergeCompanyAgentDefaults({ adapterType: "hermes_local", adapterConfig: {
        hermesCommand: "/synthetic/runner", persistSession: false,
      } }, "hermes_local", input.adapterConfig);
      return record;
    });
    await render("hermes_local");
    await click(action);
    // Initial setup creation intentionally sends no budgets so the server can overlay defaults.
    expect(api.create.mock.calls[0][1].adapterConfig).toEqual({});
    const writes = [...api.update.mock.calls, ...api.hire.mock.calls];
    expect(writes.length).toBeGreaterThan(0);
    for (const call of writes) {
      expect(call[1].adapterConfig).toMatchObject({
        hermesCommand: "/synthetic/runner", maxTurnsPerRun: 1000, timeoutSec: 20000, persistSession: false,
      });
    }
  });
  it.each([20, 37])("preserves %i-turn operator defaults returned by setup creation", async (maxTurnsPerRun) => {
    api.defaults.mockResolvedValue({ adapterType: "hermes_local" });
    const create = api.create.getMockImplementation()!;
    api.create.mockImplementation(async (company, input) => {
      const record = await create(company, input);
      record.adapterConfig = mergeCompanyAgentDefaults({ adapterType: "hermes_local", adapterConfig: {
        maxTurnsPerRun, timeoutSec: 300, persistSession: false,
      } }, "hermes_local", input.adapterConfig);
      return record;
    });
    await render("hermes_local");
    await click("Finish setup");
    expect(api.hire.mock.calls[0][1].adapterConfig).toMatchObject({ maxTurnsPerRun, timeoutSec: 300, persistSession: false });
  });
  it("does not implicitly enable persistence for a selected company bridge", async () => {
    api.defaults.mockResolvedValue({ adapterType: "hermes_local" });
    await render("hermes_local");
    await click("Finish setup");
    expect(api.hire.mock.calls[0][1].adapterConfig).toMatchObject({ maxTurnsPerRun: 1000, timeoutSec: 20000, persistSession: false });
  });
  it.each([{ turns: 7, timeout: 77 }, { turns: 1000, timeout: 0 }])("preserves explicit saved budgets $turns/$timeout when completing setup", async ({ turns, timeout }) => {
    api.defaults.mockResolvedValue({ adapterType: "hermes_local" });
    const create = api.create.getMockImplementation()!;
    api.create.mockImplementation(async (company, input) => {
      const record = await create(company, input);
      record.adapterType = "hermes_local";
      record.adapterConfig = { hermesCommand: "/synthetic/runner", provider: "synthetic-provider", model: "synthetic-model", maxTurnsPerRun: turns, timeoutSec: timeout, persistSession: false, env: { PAPERCLIP_HERMES_COMPANY_CONFIG: "/synthetic/policy.json" } };
      return record;
    });
    await render("hermes_local");
    await click("Finish setup");
    expect(api.hire).toHaveBeenCalledWith("company-1", expect.objectContaining({
      adapterConfig: expect.objectContaining({ hermesCommand: "/synthetic/runner", provider: "synthetic-provider", model: "synthetic-model", maxTurnsPerRun: turns, timeoutSec: timeout, persistSession: false, env: { PAPERCLIP_HERMES_COMPANY_CONFIG: "/synthetic/policy.json" } }),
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
