// Puts the built extension together in dist/: the compiled popup script next to the manifest and page.
// A script rather than `cp`, so the build also works in a Windows terminal.
import { cpSync } from "node:fs";

cpSync("public", "dist", { recursive: true });
cpSync("dist/src", "dist", { recursive: true });
