import { existsSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

const repoRoot = fileURLToPath(new URL("../", import.meta.url));
const envFile = fileURLToPath(new URL("../.env", import.meta.url));
if (existsSync(envFile)) process.loadEnvFile(envFile);
process.env.PITWALL_DATA_DIR = resolve(repoRoot, process.env.PITWALL_DATA_DIR ?? "data/server");

export default { agentRules: false, experimental: { agentUpgrade: false } };
