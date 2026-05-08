/**
 * App Manager – manages worker app lifecycle inside the container.
 *
 * Each worker app lives under /workspace/<name>/ and is scaffolded
 * from the pre-baked React + Vite template.
 */

import { spawn } from "child_process";
import path from "path";
import fs from "fs/promises";
import archiver from "archiver";

const WORKSPACE = process.env.WORKSPACE_DIR || "/workspace";
const TEMPLATE_DIR = process.env.TEMPLATE_DIR || "/template";
const BASE_PORT = parseInt(process.env.BASE_PORT || "3001", 10);

class AppManager {
  /**
   * @param {import('./telemetry').Telemetry} telemetry
   */
  constructor(telemetry) {
    this.telemetry = telemetry;
    /** @type {Map<string, {name: string, status: string, port: number|null, process: import('child_process').ChildProcess|null, preview_url: string|null}>} */
    this.apps = new Map();
    this._nextPort = BASE_PORT;
  }

  /** Scaffold a new app from the template. */
  async createApp(name) {
    if (this.apps.has(name)) {
      return this._info(name);
    }

    const dest = path.join(WORKSPACE, name);
    await fs.cp(TEMPLATE_DIR, dest, { recursive: true });

    // Install dependencies (uses pre-cached node_modules when possible)
    await this._exec("npm", ["install", "--prefer-offline"], dest);

    const port = this._nextPort++;
    this.apps.set(name, {
      name,
      status: "created",
      port,
      process: null,
      preview_url: null,
    });

    this.telemetry.log("app_created", { name, port });
    return this._info(name);
  }

  /** Start the Vite dev server for an app. */
  async startApp(name) {
    const app = this.apps.get(name);
    if (!app) throw new Error(`App "${name}" not found`);
    if (app.status === "running") return this._info(name);

    const dir = path.join(WORKSPACE, name);
    const child = spawn("npx", ["vite", "--port", String(app.port), "--host", "0.0.0.0"], {
      cwd: dir,
      stdio: "pipe",
      env: { ...process.env, PORT: String(app.port) },
    });

    child.stdout.on("data", (d) =>
      this.telemetry.log("app_stdout", { name, data: d.toString() })
    );
    child.stderr.on("data", (d) =>
      this.telemetry.log("app_stderr", { name, data: d.toString() })
    );
    child.on("exit", (code) => {
      this.telemetry.log("app_exited", { name, code });
      if (app.status === "running") app.status = "stopped";
    });

    app.process = child;
    app.status = "running";
    app.preview_url = `http://0.0.0.0:${app.port}`;

    this.telemetry.log("app_started", { name, port: app.port });
    return this._info(name);
  }

  /** Stop the dev server for an app. */
  async stopApp(name) {
    const app = this.apps.get(name);
    if (!app) throw new Error(`App "${name}" not found`);
    if (app.process) {
      app.process.kill("SIGTERM");
      app.process = null;
    }
    app.status = "stopped";
    this.telemetry.log("app_stopped", { name });
  }

  /** Delete an app and its files. */
  async deleteApp(name) {
    await this.stopApp(name).catch(() => {});
    const dir = path.join(WORKSPACE, name);
    await fs.rm(dir, { recursive: true, force: true });
    this.apps.delete(name);
    this.telemetry.log("app_deleted", { name });
  }

  /** Package app as a zip archive (returns an archiver stream). */
  async exportApp(name) {
    const app = this.apps.get(name);
    if (!app) throw new Error(`App "${name}" not found`);

    const dir = path.join(WORKSPACE, name);
    const archive = archiver("zip", { zlib: { level: 9 } });
    archive.directory(dir, name);

    this.telemetry.log("app_exported", { name });
    return archive;
  }

  /** Return all apps as plain objects. */
  listApps() {
    return Array.from(this.apps.values()).map((a) => ({
      name: a.name,
      status: a.status,
      port: a.port,
      preview_url: a.preview_url,
    }));
  }

  /** Build a plain info object for a single app. */
  _info(name) {
    const a = this.apps.get(name);
    return {
      name: a.name,
      status: a.status,
      port: a.port,
      preview_url: a.preview_url,
    };
  }

  /** Run a command and wait for it to finish. */
  _exec(cmd, args, cwd) {
    return new Promise((resolve, reject) => {
      const child = spawn(cmd, args, { cwd, stdio: "pipe" });
      let out = "";
      child.stdout.on("data", (d) => (out += d));
      child.stderr.on("data", (d) => (out += d));
      child.on("exit", (code) => {
        if (code === 0) resolve(out);
        else reject(new Error(`${cmd} exited with code ${code}: ${out}`));
      });
    });
  }

  /** Recursively list files in an app directory (excludes node_modules). */
  async listFiles(name, subdir = "") {
    const app = this.apps.get(name);
    if (!app) throw new Error(`App "${name}" not found`);

    const dir = path.join(WORKSPACE, name, subdir);
    const entries = await fs.readdir(dir, { withFileTypes: true });
    let files = [];

    for (const entry of entries) {
      if (entry.name === "node_modules" || entry.name === ".git") continue;
      const rel = subdir ? `${subdir}/${entry.name}` : entry.name;
      if (entry.isDirectory()) {
        files.push({ path: rel, type: "dir" });
        const children = await this.listFiles(name, rel);
        files = files.concat(children);
      } else {
        files.push({ path: rel, type: "file" });
      }
    }
    return files;
  }

  /** Read a single file from an app directory. */
  async readFile(name, filePath) {
    const app = this.apps.get(name);
    if (!app) throw new Error(`App "${name}" not found`);

    // Path traversal protection
    const resolved = path.resolve(WORKSPACE, name, filePath);
    const appDir = path.resolve(WORKSPACE, name);
    if (!resolved.startsWith(appDir + path.sep) && resolved !== appDir) {
      throw new Error("Path outside app directory");
    }

    return fs.readFile(resolved, "utf-8");
  }
}

export { AppManager };
