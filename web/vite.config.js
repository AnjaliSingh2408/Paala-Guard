import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // The dashboard imports shared/strings_hi.json and the agent's advice library from outside web/.
  server: { fs: { allow: [".."] } },
});
