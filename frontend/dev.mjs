import { once } from "node:events";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";
import { createDashboard } from "./server.mjs";

const api = createDashboard({
  directory: process.env.PITWALL_DATA_DIR ?? "data/server",
  token: process.env.PITWALL_TOKEN,
  admin: process.env.PITWALL_ADMIN_TOKEN,
});
api.listen(Number(process.env.PITWALL_PORT ?? 8000), process.env.PITWALL_HOST ?? "::");
await once(api, "listening");

let vite;
try {
  vite = await createServer({
    root: fileURLToPath(new URL(".", import.meta.url)),
    server: {
      host: "localhost",
      proxy: {
        "/api": { target: `http://127.0.0.1:${api.address().port}`, changeOrigin: true },
      },
    },
  });
  await vite.listen();
  vite.printUrls();
} catch (error) {
  await vite?.close();
  api.close();
  throw error;
}
for (const signal of ["SIGINT", "SIGTERM"]) {
  process.once(signal, async () => {
    await vite.close();
    api.close();
  });
}
