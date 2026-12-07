import { readFile } from "node:fs/promises";
import { z } from "zod";

// Operator-owned, nonsecret runtime preferences. No tokens, arbitrary env or homes.
const configSchema = z.object({
  hermesCommand: z.string().min(1).optional(),
  model: z.string().min(1).optional(), provider: z.string().min(1).optional(),
  maxTurnsPerRun: z.number().int().positive().optional(),
  timeoutSec: z.number().nonnegative().optional(), graceSec: z.number().nonnegative().optional(),
  persistSession: z.boolean().optional(), quiet: z.boolean().optional(),
  env: z.object({ PAPERCLIP_HERMES_COMPANY_CONFIG: z.string().min(1).optional() }).strict().optional(),
}).strict();
const entrySchema = z.object({ adapterType: z.string().min(1), adapterConfig: configSchema.default({}) }).strict();
export type CompanyAgentDefaults = z.infer<typeof entrySchema>;

export async function companyAgentDefaults(companyId: string): Promise<CompanyAgentDefaults | undefined> {
  const file = process.env.PAPERCLIP_COMPANY_AGENT_DEFAULTS_FILE;
  if (!file) return undefined;
  // Fail closed on bad operator config; never print its contents in an API error.
  try {
    const parsed: unknown = JSON.parse(await readFile(file, "utf8"));
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error();
    if (!Object.hasOwn(parsed, companyId)) return undefined;
    return entrySchema.parse((parsed as Record<string, unknown>)[companyId]);
  } catch { throw new Error("Invalid company agent defaults configuration"); }
}

export function mergeCompanyAgentDefaults(
  defaults: CompanyAgentDefaults | undefined, adapterType: string,
  explicit: Record<string, unknown>,
): Record<string, unknown> {
  if (!defaults || defaults.adapterType !== adapterType) return explicit;
  return { ...defaults.adapterConfig, ...explicit,
    ...(defaults.adapterConfig.env || explicit.env ? {
      env: { ...defaults.adapterConfig.env, ...(explicit.env as Record<string, unknown> | undefined) },
    } : {}),
  };
}
