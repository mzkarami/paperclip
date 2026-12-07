import { afterEach, describe, expect, it } from "vitest";
import { mkdtemp, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { companyAgentDefaults, mergeCompanyAgentDefaults } from "./company-agent-defaults.js";
const previous = process.env.PAPERCLIP_COMPANY_AGENT_DEFAULTS_FILE;
let directory: string | undefined;
afterEach(async () => {
  if (previous === undefined) delete process.env.PAPERCLIP_COMPANY_AGENT_DEFAULTS_FILE;
  else process.env.PAPERCLIP_COMPANY_AGENT_DEFAULTS_FILE = previous;
  if (directory) await rm(directory, { recursive: true, force: true });
});
describe("company operator defaults", () => {
  it("has no implicit or wildcard company policy and rejects secret-bearing config", async () => {
    delete process.env.PAPERCLIP_COMPANY_AGENT_DEFAULTS_FILE;
    expect(await companyAgentDefaults("synthetic-company")).toBeUndefined();
    directory = await mkdtemp(join(tmpdir(), "company-agent-defaults-"));
    const file = join(directory, "defaults.json");
    process.env.PAPERCLIP_COMPANY_AGENT_DEFAULTS_FILE = file;
    await writeFile(file, JSON.stringify({ "*": { adapterType: "hermes_local" } }));
    expect(await companyAgentDefaults("synthetic-company")).toBeUndefined();
    await writeFile(file, JSON.stringify({ "synthetic-company": { adapterType: "hermes_local", adapterConfig: { env: { TOKEN: "synthetic-secret" } } } }));
    await expect(companyAgentDefaults("synthetic-company")).rejects.toThrow("Invalid company agent defaults configuration");
  });
  it("preserves explicit config and env values without crossing adapter choices", () => {
    const defaults = { adapterType: "hermes_local", adapterConfig: { model: "default-model", maxTurnsPerRun: 20,
      env: { PAPERCLIP_HERMES_COMPANY_CONFIG: "/synthetic/default.json" } } };
    const explicit = { model: "manual-model", env: { PAPERCLIP_HERMES_COMPANY_CONFIG: "/synthetic/manual.json" } };
    expect(mergeCompanyAgentDefaults(defaults, "hermes_local", explicit)).toEqual({ ...explicit, maxTurnsPerRun: 20 });
    expect(mergeCompanyAgentDefaults(defaults, "process", explicit)).toBe(explicit);
  });
});
