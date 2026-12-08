/** Optional browser lifecycle drill: npm playwright environment and built ui/dist required. */
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";

const { chromium } = createRequire(import.meta.url)("playwright");
const server = createServer(async (request, response) => {
  const path = new URL(request.url, "http://localhost").pathname;
  const file = path === "/" ? "index.html" : /^\/assets\/[a-z0-9._-]+$/i.test(path) ? path.slice(1) : "";
  if (!file) { response.writeHead(404).end(); return; }
  const kind = file.endsWith(".js") ? "application/javascript" : file.endsWith(".css") ? "text/css" : file.endsWith(".woff2") ? "font/woff2" : "text/html";
  try {
    response.writeHead(200, { "content-type": kind });
    response.end(await readFile(fileURLToPath(new URL(`./dist/${file}`, import.meta.url))));
  } catch { response.end(); }
});
await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
let browser;
try {
  browser = await chromium.launch({
    executablePath: process.env.PHAROS_CHROMIUM,
    headless: true, args: ["--no-sandbox"],
  });
  const url = `http://127.0.0.1:${server.address().port}`;
  const setup = async mode => {
    const page = await browser.newPage();
    const errors = [], posts = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.addInitScript(() => {
      window.testRequests = [];
      window.testTracks = [];
      Object.defineProperty(navigator.mediaDevices, "getUserMedia", {
        value: constraints => new Promise((resolve, reject) => {
          window.testRequests.push(constraints);
          window.allowTestCapture = () => {
            const canvas = document.createElement("canvas");
            canvas.width = 160; canvas.height = 120;
            canvas.getContext("2d").fillRect(0, 0, 160, 120);
            const stream = canvas.captureStream(15);
            window.testTracks.push(...stream.getTracks());
            resolve(stream);
          };
          window.denyTestCapture = () => reject(new DOMException("Synthetic denial", "NotAllowedError"));
        }),
      });
    });
    await page.route("**/api/**", route => {
      const request = route.request();
      if (request.url().endsWith("/capabilities")) {
        if (mode === "private" && request.headers().authorization !== "Bearer private-session") {
          return route.fulfill({ status: 401 });
        }
        return route.fulfill({ json: { mode, authorized: mode !== "disabled", video_decoder_available: true } });
      }
      if (request.method() === "POST") posts.push(request.postDataJSON());
      // A deliberately protected unrelated App endpoint must not surface in media view.
      return route.fulfill({ status: 401, json: { detail: "Unrelated procurement authorization" } });
    });
    await page.goto(url);
    await page.getByRole("button", { name: "Jobsite media" }).click();
    return { page, errors, posts };
  };

  // The public/disabled profile never talks to the camera before capability is verified.
  {
    const { page, errors, posts } = await setup("disabled");
    await page.getByText("Native media unavailable").waitFor();
    assert.equal(await page.getByRole("button", { name: "Start live capture" }).isDisabled(), true);
    assert.equal(await page.evaluate(() => window.testRequests.length), 0);
    assert.deepEqual(posts, []);
    assert.deepEqual(errors, []);
    await page.close();
  }
  // A denied browser permission leaves no recording and presents a recoverable status.
  {
    const { page, errors, posts } = await setup("local");
    await page.getByRole("button", { name: "Start live capture" }).click();
    await page.evaluate(() => window.denyTestCapture());
    await page.getByRole("alert").filter({ hasText: "permission was denied" }).waitFor();
    assert.equal(await page.getByRole("button", { name: "Start live capture" }).isEnabled(), true);
    assert.deepEqual(posts, []);
    assert.deepEqual(errors, []);
    await page.close();
  }
  // Canceling the in-app permission wait stops the late-granted track before any recording starts.
  {
    const { page, errors, posts } = await setup("local");
    await page.getByLabel("Capture mode").selectOption("camera");
    await page.getByRole("button", { name: "Start live capture" }).click();
    await page.getByRole("button", { name: "Stop live capture" }).click();
    await page.evaluate(() => window.allowTestCapture());
    await page.waitForFunction(() => window.testTracks.length === 1 && window.testTracks[0].readyState === "ended");
    assert.equal(await page.evaluate(() => window.testRequests[0].audio), false);
    assert.equal(await page.getByLabel("Live camera preview").count(), 0);
    assert.deepEqual(posts, []);
    assert.deepEqual(errors, []);
    await page.close();
  }
  // Workbench teardown turns the hardware off while camera preview and recorder are active.
  {
    const { page, errors, posts } = await setup("local");
    await page.getByLabel("Capture mode").selectOption("camera");
    await page.getByRole("button", { name: "Start live capture" }).click();
    await page.evaluate(() => window.allowTestCapture());
    await page.getByLabel("Live camera preview").waitFor();
    await page.getByRole("button", { name: "Vendor desk" }).click();
    await page.waitForFunction(() => window.testTracks[0].readyState === "ended");
    assert.deepEqual(posts, []);
    assert.deepEqual(errors, []);
    await page.close();
  }
  // Private auth retries in memory only, without recording, and makes no changes to procurement pages.
  {
    const { page, errors, posts } = await setup("private");
    await page.getByLabel("Private access token").fill("wrong-token");
    await page.getByRole("button", { name: "Connect private media" }).click();
    await page.getByRole("alert").getByText("Access token not accepted.").waitFor();
    await page.getByLabel("Private access token").fill("private-session");
    await page.getByRole("button", { name: "Connect private media" }).click();
    await page.getByText("Private server connected").waitFor();
    assert.equal(await page.getByText("Unrelated procurement authorization").count(), 0);
    assert.equal(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]).includes("private-session")), false);
    assert.equal(await page.evaluate(() => window.testRequests.length), 0);
    assert.deepEqual(posts, []);
    assert.deepEqual(errors, []);
    await page.close();
  }

  console.log("Five Chromium access and lifecycle checks passed.");
} finally {
  await browser?.close();
  server.close();
}
